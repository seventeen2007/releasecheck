import json, subprocess, sys, tempfile, threading, unittest
from pathlib import Path
from demo.server import make_server
from releasecheck.cli import canonical, same_origin, fetch, run, render, load_manifest, Page

class Checks(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server=make_server()
        cls.thread=threading.Thread(target=cls.server.serve_forever,daemon=True);cls.thread.start()
        cls.base=f"http://127.0.0.1:{cls.server.server_port}"
    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown();cls.server.server_close();cls.thread.join()
    def setUp(self):
        self.server.requests.clear()
    def run_paths(self,*paths,**kw):
        return run({"base_url":self.base,"checks":[{"path":p} for p in paths]},**kw)
    def test_status_and_assertions(self):
        r=run({"base_url":self.base,"checks":[{"path":"/","contains":["Demo Store"],"status":200}]})
        self.assertEqual(r["summary"]["passed"],1)
    def test_expected_non200(self):
        r=run({"base_url":self.base,"checks":[{"path":"/missing","status":404,"accessibility":False}]})
        self.assertTrue(r["results"][0]["passed"])
    def test_missing_assertion(self):
        r=run({"base_url":self.base,"checks":[{"path":"/","contains":["not present"]}]})
        self.assertIn("Expected text absent",r["results"][0]["issues"][0])
    def test_redirect(self):
        r=self.run_paths("/redirect")
        self.assertEqual(r["results"][0]["final_url"],self.base+"/catalog")
        self.assertEqual(r["results"][0]["redirects"],[self.base+"/catalog"])
    def test_cross_origin_redirect(self):
        r=self.run_paths("/external")
        self.assertIn("Cross-origin",r["results"][0]["issues"][0])
        self.assertEqual(self.server.requests,["/external"])
    def test_loop(self):
        self.assertIn("Redirect loop",self.run_paths("/loop")["results"][0]["issues"][0])
    def test_redirect_limit(self):
        self.assertIn("Redirect limit",self.run_paths("/r1")["results"][0]["issues"][0])
        self.assertEqual(self.server.requests,["/r1","/r2","/r3","/r4"])
    def test_timeout(self):
        r=self.run_paths("/slow",timeout=0.1)
        self.assertFalse(r["results"][0]["passed"])
        self.assertIn("Timeout",r["results"][0]["issues"][0])
    def test_oversize(self):
        self.assertIn("body limit",self.run_paths("/oversize")["results"][0]["issues"][0])
    def test_default_no_links(self):
        self.run_paths("/")
        self.assertEqual(self.server.requests,["/"])
    def test_links_optin_and_cap(self):
        r=self.run_paths("/",links=1)
        self.assertEqual(r["summary"]["links_checked"],1)
        self.assertEqual(r["summary"]["links_skipped_due_to_limit"],1)
        self.assertEqual(self.server.requests,["/","/catalog"])
    def test_broken_link_dedup_no_recursion_or_query(self):
        r=self.run_paths("/",links=10)
        self.assertEqual(self.server.requests,["/","/catalog","/missing"])
        self.assertEqual(r["summary"]["failed"],1)
    def test_manifest_origin(self):
        with self.assertRaisesRegex(ValueError,"Cross-origin"):
            self.run_paths("https://example.invalid")
        self.assertEqual(self.server.requests,[])
    def test_url_validation(self):
        for u in ("file:///etc/passwd","http://u:p@localhost","http://x:99999","https://a/\r","https://a/\\x"):
            with self.subTest(u=u),self.assertRaises(ValueError):canonical(u)
    def test_manifest_limit(self):
        with self.assertRaises(ValueError):self.run_paths(*(["/"]*26))
        with self.assertRaises(ValueError):self.run_paths("/",links=31)
        with self.assertRaises(ValueError):self.run_paths("/",timeout=11)
    def test_accessibility(self):
        r=self.run_paths("/bad");issues=r["results"][0]["warnings"]
        self.assertEqual(len(issues),4)
        self.assertTrue(r["results"][0]["passed"])
    def test_labels(self):
        p=Page();p.feed('<html lang="en"><title>Good</title><label>Wrapped<input></label><span id="a">Name</span><input aria-labelledby="a"><input aria-label="Other"><img alt="">')
        self.assertEqual(p.audit(),[])
    def test_html_escape(self):
        out=render(self.run_paths("/escape"))
        self.assertIn("&lt;script&gt;",out)
        self.assertNotIn("<script>alert(1)</script>",out)
    def test_cli_entrypoint_and_outputs(self):
        with tempfile.TemporaryDirectory() as temp:
            out=Path(temp)/"report"
            command=[sys.executable,"-m","releasecheck","--url",self.base,"--authorized","--links","2","--output",str(out)]
            p=subprocess.run(command,capture_output=True,text=True)
            self.assertEqual(p.returncode,1,p.stderr)
            self.assertEqual(json.loads((out/"report.json").read_text())["summary"]["failed"],1)
            self.assertTrue((out/"report.html").is_file())
            p2=subprocess.run(command,capture_output=True,text=True)
            self.assertEqual(p2.returncode,2)
    def test_cli_rejects_without_auth(self):
        with tempfile.TemporaryDirectory() as temp:
            p=subprocess.run([sys.executable,"-m","releasecheck","--url",self.base,"--output",str(Path(temp)/"report")],capture_output=True,text=True)
            self.assertEqual(p.returncode,2)
            self.assertEqual(self.server.requests,[])
if __name__=="__main__":unittest.main()
