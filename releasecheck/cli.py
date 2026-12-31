"""Strict manifest-driven, same-origin smoke testing. Standard library only."""
from __future__ import annotations

import argparse
import datetime as dt
import html
import http.client
import json
import socket
import ssl
import sys
import time
from dataclasses import asdict, dataclass, field
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urljoin, urlsplit, urlunsplit

MAX_URL = 2048
MAX_BODY = 1_000_000
MAX_CHECKS = 25
MAX_LINKS = 30
MAX_REDIRECTS = 3
MAX_ASSERTIONS = 10
MAX_TIMEOUT = 10


def canonical(url: str) -> str:
    if not isinstance(url, str) or not url or len(url) > MAX_URL or any(ord(c) < 33 or ord(c) == 127 for c in url) or "\\" in url:
        raise ValueError("Invalid URL characters or length")
    u = urlsplit(url)
    if u.scheme not in ("http", "https") or not u.hostname or u.username is not None or u.password is not None:
        raise ValueError("Only HTTP(S) URLs without credentials are supported")
    port = u.port
    host = u.hostname.lower()
    if ":" in host:
        host = f"[{host}]"
    netloc = host + (f":{port}" if port is not None and port != (443 if u.scheme == "https" else 80) else "")
    return urlunsplit((u.scheme, netloc, u.path or "/", u.query, ""))


def origin(url: str) -> tuple[str, str]:
    u = urlsplit(canonical(url))
    return u.scheme, u.netloc


def same_origin(base: str, candidate: str) -> str:
    result = canonical(urljoin(base, candidate))
    if origin(result) != origin(base):
        raise ValueError("Cross-origin URL blocked")
    return result


@dataclass
class Result:
    url: str
    kind: str
    passed: bool = False
    status: int | None = None
    latency_ms: int | None = None
    final_url: str | None = None
    redirects: list[str] = field(default_factory=list)
    issues: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    discovered: list[str] = field(default_factory=list)


class Page(HTMLParser):
    """Small HTML smoke checks, not a full accessibility audit."""
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.links = []
        self.ids = set()
        self.labels = set()
        self.controls = []
        self.in_title = False
        self.title = []
        self.label_depth = 0
        self.issues = []
        self.lang = False

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if a.get("id"):
            self.ids.add(a["id"])
        if tag == "html":
            self.lang = bool((a.get("lang") or "").strip())
        elif tag == "title":
            self.in_title = True
        elif tag == "label":
            self.label_depth += 1
            if a.get("for"):
                self.labels.add(a["for"])
        elif tag == "img" and "alt" not in a:
            self.issues.append("Image has no alt attribute")
        elif tag == "a" and a.get("href"):
            self.links.append(a["href"])
        if tag in ("input", "textarea", "select"):
            if tag == "input" and (a.get("type") or "text").lower() in ("hidden", "submit", "reset", "button", "image"):
                return
            self.controls.append((tag, a, self.label_depth > 0))

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        self.handle_endtag(tag)

    def handle_endtag(self, tag):
        if tag == "title":
            self.in_title = False
        if tag == "label":
            self.label_depth = max(0, self.label_depth - 1)

    def handle_data(self, data):
        if self.in_title:
            self.title.append(data)

    def audit(self):
        if not "".join(self.title).strip():
            self.issues.append("Missing or empty page title")
        if not self.lang:
            self.issues.append("Missing document language")
        for tag, a, wrapping in self.controls:
            refs = (a.get("aria-labelledby") or "").split()
            if not (wrapping or a.get("id") in self.labels or (a.get("aria-label") or "").strip() or (refs and all(ref in self.ids for ref in refs))):
                self.issues.append(f"Unlabelled {tag}: {a.get('id') or a.get('name') or '(unnamed)'}")
        return self.issues


def fetch(url, timeout, redirects=MAX_REDIRECTS, max_body=MAX_BODY):
    """Fetch GET, no proxy auto-discovery, credentials, cookies, or external redirects."""
    start = time.monotonic()
    deadline = start + timeout
    current = canonical(url)
    visited = {current}
    chain = []
    while True:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError("Total request deadline exceeded")
        u = urlsplit(current)
        con = (http.client.HTTPSConnection(u.hostname, u.port or 443, timeout=remaining, context=ssl.create_default_context())
               if u.scheme == "https" else http.client.HTTPConnection(u.hostname, u.port or 80, timeout=remaining))
        try:
            target = urlunsplit(("", "", u.path or "/", u.query, ""))
            con.request("GET", target, headers={"User-Agent": "ReleaseCheck/1.0 (authorized smoke test)", "Accept": "text/html,application/json,text/plain,*/*", "Accept-Encoding": "identity", "Connection": "close"})
            response = con.getresponse()
            status = response.status
            if status in (301, 302, 303, 307, 308):
                location = response.getheader("Location")
                if not location:
                    raise ValueError("Redirect has no Location header")
                nxt = same_origin(current, location)
                if nxt in visited:
                    raise ValueError("Redirect loop")
                if len(chain) >= redirects:
                    raise ValueError("Redirect limit exceeded")
                chain.append(nxt)
                visited.add(nxt)
                current = nxt
                continue
            content_type = response.getheader("Content-Type", "").lower()
            declared = response.getheader("Content-Length")
            if declared and int(declared) > max_body:
                raise ValueError("Response exceeds body limit")
            chunks = []
            size = 0
            while True:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise TimeoutError("Total request deadline exceeded")
                # http.client may detach the socket for closing responses; the
                # original connection's socket can then be unavailable.
                sock = con.sock
                if sock is None and response.fp is not None:
                    sock = getattr(getattr(response.fp, "raw", None), "_sock", None)
                if sock is not None:
                    sock.settimeout(remaining)
                chunk = response.read1(min(65536, max_body + 1 - size))
                if not chunk:
                    break
                chunks.append(chunk)
                size += len(chunk)
                if size > max_body:
                    raise ValueError("Response exceeds body limit")
            elapsed = round((time.monotonic() - start) * 1000)
            return status, content_type, b"".join(chunks), current, chain, elapsed
        finally:
            con.close()


def execute(url, check, timeout, kind, collect=False):
    result = Result(url=url, kind=kind)
    try:
        status, content_type, body, final_url, redirects, ms = fetch(url, timeout)
        result.status, result.final_url, result.redirects, result.latency_ms = status, final_url, redirects, ms
        if status != check.get("status", 200):
            result.issues.append(f"Expected HTTP {check.get('status', 200)}, observed {status}")
        if ms > check.get("max_latency_ms", timeout * 1000):
            result.issues.append(f"Latency exceeds {check.get('max_latency_ms', timeout * 1000)} ms")
        decoded = body.decode("utf-8", errors="replace")
        for expected in check.get("contains", []):
            if expected not in decoded:
                result.issues.append("Expected text absent: " + expected[:120])
        if "text/html" in content_type:
            page = Page()
            page.feed(decoded)
            page.close()
            if check.get("accessibility", True):
                result.warnings.extend(page.audit())
            if collect:
                # Links are candidates only; no forms, scripts, images or embedded URLs.
                # Ignore queries to avoid accidentally invoking actions via GET.
                seen = set()
                for href in page.links:
                    if href.startswith("#") or href.startswith("?"):
                        continue
                    try:
                        dest = same_origin(final_url, href)
                        if urlsplit(dest).query or dest in seen:
                            continue
                        seen.add(dest)
                        result.discovered.append(dest)
                    except (ValueError, UnicodeError):
                        continue
        elif check.get("accessibility") is True:
            result.warnings.append("Accessibility smoke check skipped: response not HTML")
        result.passed = not result.issues
    except (OSError, http.client.HTTPException, ValueError, UnicodeError) as exc:
        result.issues.append(f"{type(exc).__name__}: {str(exc)[:200]}")
    return result


def load_manifest(raw):
    if not isinstance(raw, dict) or set(raw) - {"base_url", "checks"}:
        raise ValueError("Manifest must contain base_url and checks only")
    base = canonical(raw.get("base_url"))
    checks = raw.get("checks")
    if not isinstance(checks, list) or not 1 <= len(checks) <= MAX_CHECKS:
        raise ValueError(f"Manifest requires 1–{MAX_CHECKS} checks")
    parsed = []
    for check in checks:
        if not isinstance(check, dict) or set(check) - {"path", "status", "contains", "max_latency_ms", "accessibility"}:
            raise ValueError("Unknown manifest check field")
        path = check.get("path")
        if not isinstance(path, str):
            raise ValueError("Each check requires a string path")
        url = same_origin(base, path)
        status = check.get("status", 200)
        if type(status) is not int or not 100 <= status <= 599:
            raise ValueError("status must be 100–599")
        contains = check.get("contains", [])
        if not isinstance(contains, list) or len(contains) > MAX_ASSERTIONS or not all(isinstance(x, str) and 0 < len(x) <= 250 for x in contains):
            raise ValueError("contains requires no more than ten nonempty strings, each <=250 chars")
        if "max_latency_ms" in check and (type(check["max_latency_ms"]) is not int or not 1 <= check["max_latency_ms"] <= 10000):
            raise ValueError("max_latency_ms must be 1–10000")
        if "accessibility" in check and type(check["accessibility"]) is not bool:
            raise ValueError("accessibility must be boolean")
        parsed.append((url, check))
    return base, parsed


def run(raw, timeout=3, links=0):
    if not 0 < timeout <= MAX_TIMEOUT or not 0 <= links <= MAX_LINKS:
        raise ValueError("Timeout or link limit out of bounds")
    base, checks = load_manifest(raw)
    results = []
    visited = {url for url, _ in checks}
    candidates = []
    for url, check in checks:
        result = execute(url, check, timeout, "assertion", bool(links))
        results.append(result)
        for dest in result.discovered:
            if dest not in visited:
                visited.add(dest)
                candidates.append(dest)
    for dest in candidates[:links]:
        # Explicit opt-in, one level only. Never execute discovered links recursively.
        results.append(execute(dest, {"accessibility": False}, timeout, "link"))
    stats = {"checks": len(results), "passed": sum(r.passed for r in results), "failed": sum(not r.passed for r in results), "warnings": sum(len(r.warnings) for r in results), "links_checked": sum(r.kind == "link" for r in results), "links_skipped_due_to_limit": max(0, len(candidates) - links)}
    return {"schema_version": 1, "generated_at": dt.datetime.now(dt.timezone.utc).isoformat(), "base_url": base, "limits": {"per_request_timeout_s": timeout, "max_body_bytes": MAX_BODY, "link_limit": links, "max_redirects": MAX_REDIRECTS}, "summary": stats, "results": [{k: v for k, v in asdict(r).items() if k != "discovered"} for r in results]}


def render(report):
    e = lambda v: html.escape(str(v), quote=True)
    s = report["summary"]
    cards = "".join(f'<div class="stat"><strong>{e(v)}</strong><span>{e(k.replace("_"," ").title())}</span></div>' for k,v in s.items() if k != "links_skipped_due_to_limit")
    rows = []
    for r in report["results"]:
        issues = "".join(f"<li>{e(x)}</li>" for x in r["issues"] + r["warnings"])
        detail = f"<ul>{issues}</ul>" if issues else "No issues"
        rows.append(f'<article class="result"><div><span class="badge {"pass" if r["passed"] else "fail"}">{"PASS" if r["passed"] else "FAIL"}</span> <span class="kind">{e(r["kind"])}</span><h2>{e(r["url"])}</h2><p>HTTP {e(r["status"] if r["status"] is not None else "—")} · {e(r["latency_ms"] if r["latency_ms"] is not None else "—")} ms</p></div><div>{detail}</div></article>')
    return '<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>ReleaseCheck report</title><style>body{font:16px/1.5 system-ui,sans-serif;background:#edf2f6;color:#162338;margin:0}main{max-width:1080px;margin:auto;padding:32px 20px}header{background:#192d40;color:white;border-radius:16px;padding:28px}header p{overflow-wrap:anywhere;color:#c2d6e4}h1{font-size:2.5rem;margin:0}h2{font-size:1rem;overflow-wrap:anywhere;margin:10px 0}.stats{display:grid;grid-template-columns:repeat(auto-fit,minmax(130px,1fr));gap:12px;margin:18px 0}.stat,.result{background:white;border:1px solid #d6e0e7;border-radius:12px;padding:18px}.stat strong{display:block;font-size:2rem}.stat span{color:#536578}.result{display:grid;grid-template-columns:1fr 1fr;gap:18px;margin:12px 0}.result p{color:#536578;margin:4px 0}.badge{font-size:.8rem;font-weight:800;padding:4px 8px;border-radius:6px}.pass{background:#d9f1e7;color:#135a42}.fail{background:#ffe3e3;color:#991a24}.kind{color:#536578;font-size:.8rem}ul{padding-left:20px;margin:3px 0}footer{color:#536578}@media(max-width:650px){.result{grid-template-columns:1fr}}</style></head><body><main><header><h1>ReleaseCheck</h1><p>Authorized web smoke check · '+e(report["base_url"])+'</p><p>'+e(report["generated_at"])+'</p></header><section class="stats" aria-label="Summary">'+cards+'</section><p>Accessibility warnings are advisory, not a compliance audit. Link checks are bounded and opt-in.</p>'+''.join(rows)+'<footer>Skipped discovered links due to limit: '+e(s["links_skipped_due_to_limit"])+' · No security scan performed.</footer></main></body></html>'


def main(argv=None):
    p = argparse.ArgumentParser(description="Check your authorized web app with bounded same-origin GET smoke tests.")
    g = p.add_mutually_exclusive_group(required=True)
    g.add_argument("--url")
    g.add_argument("--manifest", type=Path)
    p.add_argument("--authorized", action="store_true", help="Confirm you own or have permission to test the target and its requested paths")
    p.add_argument("--timeout", type=float, default=3)
    p.add_argument("--links", type=int, default=0, metavar="N", help="Opt in to up to N discovered same-origin link checks (max 30)")
    p.add_argument("--output", type=Path, required=True)
    args = p.parse_args(argv)
    if not args.authorized:
        p.error("--authorized is required")
    try:
        raw = json.loads(args.manifest.read_text(encoding="utf-8")) if args.manifest else {"base_url": args.url, "checks": [{"path": args.url}]}
        if args.output.exists():
            raise ValueError("Output directory must not exist")
        report = run(raw, args.timeout, args.links)
        args.output.mkdir(parents=True, exist_ok=False)
        (args.output / "report.json").write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        (args.output / "report.html").write_text(render(report), encoding="utf-8")
        print(json.dumps(report["summary"]))
        return 1 if report["summary"]["failed"] else 0
    except (OSError, ValueError, TypeError) as exc:
        print(f"ReleaseCheck: {exc}", file=sys.stderr)
        return 2
