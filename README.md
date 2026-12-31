# ReleaseCheck
A small, standard-library Python tool for release smoke checks on web applications you own or have explicit permission to test. It checks HTTP status, elapsed time, expected response text, basic HTML accessibility signals, and optionally a bounded number of direct same-origin links.

**Not a security scanner, load tester or full accessibility audit.** It uses ordinary GET requests and does not log in, bypass restrictions, execute JavaScript, submit forms, or download third-party resources. This is an independent software portfolio project, not a client case study.

## Quick start
Python 3.10+; tested on Python 3.12/Linux. No runtime dependencies or API keys.

From this directory:
```sh
python -m releasecheck --url http://127.0.0.1:8766/ --authorized --output my-report
```
Start the synthetic fixture first, as explained below. For your own authorized target, replace the URL. The flag confirms that you have permission for every requested path. The output directory must not exist; this prevents overwriting an existing report.

Optional installation (requires setuptools available to the build environment): `python -m pip install .`, then use `releasecheck` instead of `python -m releasecheck`.

## Reproducible local demo
Terminal 1:
```sh
python -m demo.server --port 8766
```
Terminal 2:
```sh
python -m releasecheck --manifest demo/manifest.json --authorized --links 5 --timeout 3 --output demo-output
```
The fixture intentionally serves a broken link and an HTML page with accessibility problems. Expected summary: 7 total checks, 5 passed, 2 failed (missing and nested pages), 4 advisory warnings, 3 links checked. The explicitly checked redirect lands on /catalog, and link checking deduplicates requested URLs but may still check a redirected destination separately. Generate your own sample reports with the demo command. The command returns exit code 1 because broken links are intentional.

## Manifests
Use a JSON manifest to declare precisely the authorized paths and expected results:
```json
{
  "base_url": "https://your-authorized-app.example/",
  "checks": [
    {"path": "/", "status": 200, "contains": ["Welcome"], "max_latency_ms": 1000},
    {"path": "/health", "status": 200, "contains": ["ok"], "accessibility": false}
  ]
}
```
All check fields besides path are optional. Defaults: status 200, no text assertions, latency threshold equal to timeout, basic accessibility smoke checks on HTML. Expected text is a case-sensitive literal substring of the decoded response, not a regex or DOM selector. Any status may be specified, including an expected 404. Non-HTML responses only produce an accessibility warning if the accessibility check is explicitly enabled.

## What gets checked

- A normal GET on each authorized manifest path, with HTTP status and elapsed milliseconds (including permitted redirects and response body transfer).
- Expected response text and optional latency threshold. HTTP/content failures make the check fail.
- HTML smoke checks: missing title, missing document language, missing image alt attribute (empty alt is allowed for decorative images), and unlabelled input/select/textarea controls. Explicit labels, wrapping labels, aria-label and references to existing aria-labelledby IDs are recognized. Warnings are advisory and do not fail the release.
- Optional direct same-origin links discovered from HTML anchors on explicitly checked pages. No recursive crawling. Fragment-only, query-bearing and non-HTTP(S) links are ignored; duplicate links and explicitly checked URLs are deduplicated. Link checks expect 200. Cross-origin links or redirects are never followed.

## Safety and limits
- The tool requires `--authorized`, supports HTTP(S) only, rejects URL credentials, verifies TLS by default, uses no browser cookies or ambient HTTP proxies, and never follows cross-origin redirects.
- At most 25 declared checks, 30 discovered link checks (default 0), 3 redirects per request and 1 MB response content. All requests are sequential, not a load test. `--timeout` is 0–10 seconds (exclusive of 0), default 3 seconds. Requests use socket timeouts plus a monotonic total deadline between redirect/body-read steps; DNS resolution and unusually slow header delivery are not hard wall-clock bounded by the standard HTTP library. Stop with Ctrl+C if the network is unresponsive.
- Some GET endpoints may have side effects; enable link checking only if all discovered same-origin paths are safe to request. Omitting queries reduces accidental action URLs but cannot identify all such paths. Avoid running against production systems unless authorized.
- No body contents are stored, but reports contain URLs (including supplied query strings), assertion strings, errors and local timestamps. Do not include secrets or private customer information in manifests or paths; review reports before sharing.
- No authentication, real browser metrics, JavaScript execution, deep crawling, image fetching, WCAG conformance or automatic remediation. Compressed or unusual-character-set content may not support accurate literal assertions. Use a browser-based tool for interactive flows and specialist accessibility testing.

## Reports and automation
The output folder contains `report.json` (structured summary and check results) and `report.html` (standalone readable report, no external resources). Open the HTML file locally. Both are generated even when checks fail. Exit codes:
- **0**: all requested checks passed; advisory warnings may remain.
- **1**: one or more checks failed.
- **2**: invalid CLI/configuration or output failure.

```sh
python -m unittest discover -s tests -v
```
Tests use a loopback-only HTTP fixture, including timeout, response size, redirect loops and limits, disallowed cross-origin redirects, opt-in link limits, deduplication, invalid manifests, accessibility and HTML escaping, and subprocess checks of the actual CLI.

## Scope and delivery
Original software sample by Fin Studio; tested against a synthetic fixture. It can be adapted to a client's documented acceptance criteria after scope and permissions are confirmed. No client names, results or private data are used.
