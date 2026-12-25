"""The chip design suite's page, in a real browser with a profile of its own, on copies of the planted designs and a server of its own.
Needs Chrome, node, Verilator 5 and a C++ compiler.

    python3 chip/tests/test_suite_page.py              under a minute
    python3 chip/tests/test_suite_page.py FOLDER       keeps the pictures there
"""
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path[:0] = [str(ROOT / "chip"), str(ROOT / "cpu"), str(HERE)]
from test_page import BROWSER  # noqa: E402

PICTURES = None
TOY = '''from chipsuite import Refused, asks
from chipsuite.stages import Tool
TITLE, ORDER, TOOL, SHOWS, PROVES, PROVES_NOT = "%s", %d, "a tool", "A thing.", "One thing.", "Another."
OPTIONS = {"period_ns": {"label": "Clock period, ns", "default": 0.0, "about": "how long a cycle lasts"}, "top": {"label": "Block", "default": "", "about": "which block"}}
def tools(): return [Tool("sh", "/bin/sh", "1")]
def run(job):
    o = job.options
    %s
'''
STAGES = {"one": ("One", 1, 'return {"status": "pass", "answer": f"One did {o[\'top\'] or \'all\'}.", "data": {"top": o["top"]}}'),
          "two": ("Two", 2, """got, _ = job.earlier("one")
    if not o["period_ns"]:
        raise Refused("Which clock period is it to aim for?", asks("period_ns", 3.6, "twice the slowest path", always="period_ns"))
    return {"status": "pass", "answer": f"Two aimed at {o['period_ns']} ns."}"""),
          "three": ("Three", 3, """job.earlier("one")
    __import__("time").sleep(1.5)
    return {"status": "pass", "answer": "Three is done."}"""),
          "four": ("Four", 4, """job.earlier("three")
    if job.earlier("one")[0]["data"]["top"] != "grid":
        raise Refused("There is no layout of a memory here.", asks("top", "grid", "the largest block without one", stage="one"))
    return {"status": "unknown", "answer": "Four is done.", "messages": [{"level": "warning", "text": "Nobody said how fast.", "help": asks("period_ns", 5)}]}"""),
          "five": ("Five", 5, """if not o["period_ns"]:
        raise Refused("This block has 9,000 cells.", asks("top", "grid (N=2)", "it is small", stage="one", other=asks("period_ns", 9, do="Take all 9,000 cells")))
    return {"status": "pass", "answer": "Five took all of it."}""")}


class Page(unittest.TestCase):
    @unittest.skipUnless(BROWSER and shutil.which("node"), "Needs Chrome and node.")
    def test_the_page(self):
        tmp = tempfile.mkdtemp(prefix="suite-page-")
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        os.environ["KERNEL_EXPLORER_HOME"] = tmp + "/home"          # never the user's own list of designs
        import server
        from chipsuite import folder, verilator
        if not verilator.tool().path:
            self.skipTest("Needs Verilator 5.")
        for name in ("thermostat", "arbiter"):
            shutil.copytree(HERE / "planted" / name, Path(tmp) / "designs" / name)
            folder.add(Path(tmp).resolve() / "designs" / name)
        self.drive("suite.mjs", server, tmp)

    @unittest.skipUnless(BROWSER and shutil.which("node"), "Needs Chrome and node.")
    def test_the_way_on(self):
        """A newcomer presses only what is in sight, on stages that need no tool: what stops them leads on."""
        tmp = tempfile.mkdtemp(prefix="suite-ease-")
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        os.environ["KERNEL_EXPLORER_HOME"] = tmp + "/home"
        import server
        from chipsuite import stages
        for name, (title, order, body) in STAGES.items():
            (Path(tmp) / "stages" / name).mkdir(parents=True)
            (Path(tmp) / "stages" / name / "stage.py").write_text(TOY % (title, order, body))
        where = mock.patch.object(stages, "STAGES", Path(tmp) / "stages")
        where.start()
        self.addCleanup(where.stop)
        for d in (stages._loaded, stages._tools):
            d.clear()
            self.addCleanup(d.clear)
        self.drive("ease.mjs", server, tmp)

    def drive(self, script, server, tmp):
        httpd, _ = server.make(0)
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
        try:
            got = subprocess.run(["node", str(HERE / script), BROWSER, f"http://127.0.0.1:{httpd.server_port}", tmp, tmp + "/designs", *([PICTURES] if PICTURES else [])],
                                 capture_output=True, text=True, timeout=600)
        finally:
            httpd.shutdown()
            httpd.server_close()
        print(got.stdout)
        self.assertEqual(got.returncode, 0, got.stdout + got.stderr)


if __name__ == "__main__":
    PICTURES = sys.argv.pop(1) if sys.argv[1:] and not sys.argv[1].startswith("-") else None
    unittest.main()
