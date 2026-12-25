"""The drawing of Layout and Layout checks, in a real browser with a profile of its own, on made-up designs and a server of its own. Needs Chrome, node, OpenROAD, KLayout, Yosys and sky130hd.

    python3 chip/stages/layout/tests/test_page.py              under three minutes
    python3 chip/stages/layout/tests/test_page.py FOLDER       keeps the pictures there
"""
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[3]
sys.path[:0] = [str(ROOT / "chip"), str(ROOT / "cpu"), str(HERE)]
import designs  # noqa: E402

BROWSER = next((p for p in ("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome", "/Applications/Brave Browser.app/Contents/MacOS/Brave Browser",
                            shutil.which("google-chrome") or "", shutil.which("chromium") or "") if p and Path(p).exists()), None)
PICTURES = None


class Page(unittest.TestCase):
    @unittest.skipUnless(BROWSER and shutil.which("node"), "Needs Chrome and node.")
    def test_the_drawing(self):
        tmp = tempfile.mkdtemp(prefix="layout-page-")
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        os.environ["KERNEL_EXPLORER_HOME"] = tmp + "/home"          # never the user's own list of designs
        import server
        from chipsuite import folder, stages
        if any(not t.path for s in ("gates", "layout", "layout_check") for t in stages.find(s).tools()):
            self.skipTest("Needs OpenROAD, KLayout, Yosys and sky130hd.")
        d = folder.add(designs.core(Path(tmp).resolve()))
        for s in ("gates", "layout"):
            stages.run(s, d)
        # The router's patches are taken out of the layout after it is drawn, so that the checks have something to show: three pieces of met3 that are too small
        file = next(Path(tmp, "home/chip/results").glob("core-*")) / "layout/route.def"
        file.write_text(re.sub(r"\s*NEW \w+ \( -?\d+ -?\d+ \) RECT \([^)]*\)", "", file.read_text()))
        stages.run("layout_check", d)
        httpd, _ = server.make(0)
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
        try:
            got = subprocess.run(["node", str(HERE / "page.mjs"), BROWSER, f"http://127.0.0.1:{httpd.server_port}", tmp, *([PICTURES] if PICTURES else [])], capture_output=True, text=True, timeout=600)
        finally:
            httpd.shutdown()
            httpd.server_close()
        print(got.stdout)
        self.assertEqual(got.returncode, 0, got.stdout + got.stderr)


if __name__ == "__main__":
    PICTURES = sys.argv.pop(1) if sys.argv[1:] and not sys.argv[1].startswith("-") else None
    unittest.main()
