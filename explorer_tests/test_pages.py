"""The pages as one product: names, the bar, light and dark, the GPU page's words and its own studio, and what the Hardware page opens on.
python3 -m unittest explorer_tests/test_pages.py   (some seconds; no compiler, network or Modal, and nothing is ever billed)"""
import contextlib
import gzip
import html
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import unittest.mock
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "cpu"), str(ROOT / "gpu")]
import control  # noqa: E402
import core  # noqa: E402
import server  # noqa: E402
import studio_here  # noqa: E402

CHROME = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
OTHERS = {"gpu": "/ide/"}               # upstream's page, which studio.js gives its bar in the browser


class Pages(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.httpd, cls.key = server.make(0)
        cls.base = f"http://127.0.0.1:{cls.httpd.server_port}"
        threading.Thread(target=cls.httpd.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()
        cls.httpd.server_close()

    def ask(self, path, body=None, **headers):
        req = urllib.request.Request(self.base + path, None if body is None else json.dumps(body).encode(), headers)
        try:
            with urllib.request.urlopen(req, timeout=60) as r:
                return r.status, r.read().decode()
        except urllib.error.HTTPError as err:
            with err:
                return err.code, err.read().decode()

    def test_every_page_has_a_name_and_a_line_about_it(self):
        self.assertEqual(set(control.CALLED), set(control.PAGES))
        self.assertEqual([p["id"] for p in control.pages() if not p["name"] or not p["about"]], [])

    def test_a_page_added_later_is_not_left_out(self):
        with unittest.mock.patch.dict(control.PAGES, {"roofline": "/roofline/"}):
            self.assertEqual(control.pages()[-1], {"id": "roofline", "name": "Roofline", "about": "", "path": "/roofline/"})

    def test_the_bar_the_title_the_heading_and_status_agree(self):
        want = [(p["path"], p["name"]) for p in control.pages()]
        for p in control.pages():
            if p["id"] in OTHERS:
                continue
            code, page = self.ask(p["path"])
            self.assertEqual(code, 200, p)
            bar = re.search(r'<nav class="kinds"[^>]*>(.*?)</nav>', page, re.S)[1]
            self.assertEqual([(html.unescape(a), html.unescape(b)) for a, b in re.findall(r'<a href="([^"]+)"[^>]*>([^<]+)</a>', bar)], want, p["id"])
            self.assertEqual([html.unescape(x) for x in re.findall(r'<a href="([^"]+)"[^>]*aria-current="page"', bar)], [p["path"]])
            self.assertEqual((re.sub("<[^>]+>", "", re.search(r"<h1>(.*?)</h1>", page)[1]), re.search(r"<title>([^<]+)</title>", page)[1]), (p["name"], p["name"]))
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            control.main(["status", "--json"])
        got = json.loads(out.getvalue())
        self.assertEqual((got["names"], set(got["about"])), ({p["id"]: p["name"] for p in control.pages()}, set(control.PAGES)))
        self.assertEqual(json.loads(self.ask("/pages.json")[1]), control.pages())

    def test_commands_on_a_page_work_from_any_folder(self):
        page = self.ask("/atlas/")[1]
        me = html.unescape(re.search(r'data-me="([^"]+)"', page)[1])
        self.assertIn(str(ROOT / "explorer.py"), me)
        for f in sorted(ROOT.glob("*/web/*.js")):
            if f.parent.parent.name not in ("chip", "profiler"):        # others are at work on these two
                self.assertEqual(re.findall(r".{0,60}python3 (?:explorer|deploy)\.py.{0,40}", f.read_text()), [], str(f.relative_to(ROOT)))

    def test_a_slow_start_leaves_no_pane_blank(self):
        for page in ("cpu", "amd", "tt", "embedded", "rtl"):
            text = (ROOT / page / "web/index.html").read_text()
            with self.subTest(page):
                self.assertIn("<b>Loading the editor</b>", text)
                blank = re.findall(r'id="(listing|out|arm|x86)"[^>]*></(?:div|section)>', text)
                self.assertEqual(blank, [])
        for page in ("amd", "tt", "embedded"):       # with a tool missing, the step stands there and not "Loading"
            script = (ROOT / page / "web/app.js").read_text()
            self.assertRegex(script, r'\$\("editor"\)\.replaceChildren\(h\("div", \{ class: "empty" \}, h\("b", \{\}, "One step left"\)', page)

    def test_a_box_on_a_page_has_room_round_its_words(self):
        for page in ("chips", "forensics"):
            text = (ROOT / page / "web/index.html").read_text()
            script = next((ROOT / page / "web").glob(page + "*.js")).read_text()
            self.assertTrue('id="about" class="help"' in text or 'class: "help"' in script, page)

    def test_only_this_user_can_start_a_studio(self):
        self.assertEqual(self.ask("/gpu/api/start", {"agreed": True})[0], 403)
        self.assertEqual(self.ask("/gpu/api/start", {"agreed": True}, **{"X-Explorer-Key": self.key})[0], 403, "a page of another site has no Origin of this one")
        with unittest.mock.patch.object(studio_here, "state", return_value={"running": False, "starting": False, "can": True, "payer": "me"}), unittest.mock.patch.object(studio_here, "subprocess", None):
            code, said = self.ask("/gpu/api/start", {}, **{"X-Explorer-Key": self.key, "Origin": self.base})
        self.assertEqual(code, 422, said)
        self.assertIn("agree to the cost first", said)

    @unittest.skipUnless(Path(CHROME).exists() and shutil.which("node"), "needs Chrome and node")
    def test_in_a_browser(self):
        # a made-up account, and nothing that could start: only what the box says and where its keys go is looked at
        started = []
        state = {"running": False, "starting": False, "url": None, "log": [], "ended": None, "can": True, "why_not": None, "command": "uv run local.py --cpu", "payer": "made-up", "cost": studio_here.COST,
                 "first": "", "why": {"ok": False, "say": "", "command": "why KERNEL.cu"}, "launch": {"command": "launch take KERNEL.cu", "say": ""}}
        with tempfile.TemporaryDirectory() as tmp, unittest.mock.patch.dict(studio_here.API, {"state": lambda _: dict(state), "start": lambda b: started.append(b) or dict(state), "stop": lambda _: dict(state)}):
            got = subprocess.run(["node", str(ROOT / "explorer_tests/pages.mjs"), CHROME, self.base, tmp, *filter(None, [os.environ.get("PICTURES")])], capture_output=True, text=True, timeout=600)
        self.assertEqual(got.returncode, 0, got.stdout + got.stderr)
        self.assertEqual(started, [], "Enter, pressed twice, agreed to pay")


class Recording(unittest.TestCase):
    def test_it_promises_nothing_that_is_not_here(self):
        sys.path.insert(0, str(ROOT / "studio/recorded"))
        import serve
        for a, b in serve.TRUE_HERE:
            self.assertEqual(len(a), len(b), "the replies keep their length, which places in them count on")
        text = gzip.decompress((ROOT / "studio/recorded/replies.json.gz").read_bytes()).decode()
        self.assertIn("on the server's GPU for free", text)             # upstream's words, which are true on its own site
        now = serve.true_here(text)
        for a, _ in serve.TRUE_HERE:
            self.assertNotIn(a, now)
        self.assertEqual(len(now), len(text))
        json.loads(now)


UV = """#!/bin/sh
echo "uv $*" >> "$CALLED"
echo "$MODAL_PROFILE" >> "$CALLED"
exec /usr/bin/python3 local.py
"""
LOCAL = """import signal, sys, time
print("Open CUDA Explorer at http://127.0.0.1:8764/auth?launch_key=sekret", flush=True)
try:
    time.sleep(60)
except KeyboardInterrupt:
    print("Stopped.")
"""


class Studio(unittest.TestCase):
    """With a made-up uv and local.py. The real ones are never started here."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        for name, text in (("uv", UV), ("local.py", LOCAL), ("modal.toml", '[someone]\ntoken_id = "x"\n[me]\ntoken_id = "y"\nactive = true\n')):
            (self.tmp / name).write_text(text)
        (self.tmp / "uv").chmod(0o755)
        env = {"PATH": f"{self.tmp}:{os.environ['PATH']}", "MODAL_CONFIG_PATH": str(self.tmp / "modal.toml"), "CALLED": str(self.tmp / "called")}
        for p in (unittest.mock.patch.dict(os.environ, env), unittest.mock.patch.multiple(studio_here, HOME=self.tmp / "home", ROOT=self.tmp, on_a_mac=lambda: True, taken=lambda: False, one_kernel=lambda: {"ok": False, "say": ""})):
            p.start()
            self.addCleanup(p.stop)
        for k in ("MODAL_PROFILE", "MODAL_TOKEN_ID"):
            os.environ.pop(k, None)
        self.addCleanup(lambda: studio_here.stop())

    def called(self):
        return (self.tmp / "called").read_text().splitlines() if (self.tmp / "called").exists() else []

    def test_nothing_starts_without_a_yes_from_the_one_who_pays(self):
        now = studio_here.state()
        self.assertEqual((now["can"], now["payer"], now["running"]), (True, "me", False))
        self.assertIn("6 cents an hour", now["cost"])
        for body in ({}, {"agreed": True}, {"payer": "me"}, {"agreed": "yes", "payer": "me"}, {"agreed": True, "payer": "someone"}):
            with self.assertRaises(studio_here.Refused, msg=body):
                studio_here.start(body)
        self.assertEqual(self.called(), [])

    def test_it_starts_says_where_and_stops(self):
        studio_here.start({"agreed": True, "payer": "me"})
        for _ in range(100):
            now = studio_here.state()
            if now["running"]:
                break
            time.sleep(0.05)
        self.assertTrue(now["running"], now)
        self.assertEqual(now["url"], "http://127.0.0.1:8764/auth?launch_key=sekret")
        self.assertNotIn("sekret", " ".join(now["log"]))
        self.assertEqual(self.called(), ["uv run local.py --cpu --no-browser", "me"])
        self.assertEqual((self.tmp / "home/studio.log").stat().st_mode & 0o77, 0, "the log holds the key")
        studio_here.start({"agreed": True, "payer": "me"})                # a second press changes nothing
        self.assertEqual(len(self.called()), 2)
        now = studio_here.stop()
        self.assertEqual((now["running"], now["starting"], now["url"], now["ended"]), (False, False, None, None))

    def test_without_an_account_it_says_what_to_do(self):
        (self.tmp / "modal.toml").unlink()
        now = studio_here.state()
        self.assertEqual((now["can"], now["payer"]), (False, None))
        self.assertIn("uv run deploy.py login", now["command"])

    def test_another_program_with_that_number_is_left_alone(self):
        other = subprocess.Popen(["sleep", "30"])
        self.addCleanup(lambda: (other.kill(), other.wait()))
        (self.tmp / "home").mkdir()
        (self.tmp / "home/studio.json").write_text(json.dumps({"pid": other.pid}))
        studio_here.stop()
        self.assertIsNone(other.poll())


class Stop(unittest.TestCase):
    def test_a_run_ends_when_it_is_stopped(self):
        said = []

        def go():
            try:
                with core.stoppable("cpu run me"):
                    core._call(["sleep", "20"], tempfile.gettempdir(), 30)
            except core.Refused as err:
                said.append(str(err))
        t = threading.Thread(target=go)
        t.start()
        began = time.monotonic()
        while not core.stop("cpu run me") and time.monotonic() - began < 5:
            time.sleep(0.02)
        t.join(10)
        self.assertEqual((said, t.is_alive()), (["Stopped."], False))
        self.assertLess(time.monotonic() - began, 10)
        self.assertFalse(core.stop("cpu run me"))


class Hardware(unittest.TestCase):
    def test_it_opens_on_a_run_that_was_never_made_here(self):
        """On the system's Python too, which is 3.9 on a Mac."""
        code = ("import sys, json; sys.path.insert(0, 'perf'); import backends; backends.load('rtl'); import perf_backend_rtl.api as a\n"
                "g = a.API['open']({'id': 'example'}); i = g['run']['id']\n"
                "print(json.dumps([g['example'], g['run']['cycles'], g['record']['causes'][0]['id'], bool(a.API['longest']({'id': i, 'cause': g['record']['causes'][0]['id']})['found']), g['run']['source'], a.API['open']({'id': i}).get('example')]))")
        for python in {sys.executable, "/usr/bin/python3"}:
            if not Path(python).exists():
                continue
            with tempfile.TemporaryDirectory() as tmp:
                got = subprocess.run([python, "-c", code], cwd=ROOT, capture_output=True, text=True, env={**os.environ, "KERNEL_EXPLORER_HOME": tmp})
                self.assertEqual(got.returncode, 0, got.stderr)
                self.assertEqual(json.loads(got.stdout), [True, 2743, "dependency", True, (ROOT / "perf/backends/rtl/planted/horner.tva").read_text(), None])

    def test_the_example_holds_nothing_private(self):
        for f in (ROOT / "perf/backends/rtl/example").glob("*.gz"):
            self.assertNotRegex(gzip.decompress(f.read_bytes()), rb"/Users/|/home/")

    def test_its_programs_say_what_their_numbers_are(self):
        for f in (ROOT / "perf/backends/rtl/designs/abacus/kernels").glob("*.matmul"):
            self.assertIn("matmul M K N: C (M x N) = A (M x K) x B (K x N)", f.read_text())


if __name__ == "__main__":
    unittest.main()
