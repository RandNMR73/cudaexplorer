"""The drawing of the gates, in a real browser with a profile of its own, on made-up designs and a server of its own. Needs Chrome, node, Yosys and sky130hd.

    python3 chip/stages/gates/tests/test_page.py              under a minute
    python3 chip/stages/gates/tests/test_page.py FOLDER       keeps the pictures there
"""
import json
import os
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
        tmp = tempfile.mkdtemp(prefix="gates-page-")
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        os.environ["KERNEL_EXPLORER_HOME"] = tmp + "/home"          # never the user's own list of designs
        import server
        from chipsuite import folder, stages
        if any(not t.path for t in stages.find("gates").tools()):
            self.skipTest("Needs Yosys and a process.")
        at = Path(tmp).resolve() / "two"
        at.mkdir()
        (at / "a.sv").write_text(designs.BLOCKS)
        (at / "chip.json").write_text(json.dumps({"title": "two adders", "files": ["a.sv"], "top": "two"}))
        shutil.copytree(ROOT / "chip/designs/fifo", at.parent / "fifo")
        for d in (at, at.parent / "fifo"):
            stages.run("gates", folder.add(d))
        title = folder.Folder(at.parent / "fifo").title
        httpd, _ = server.make(0)
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
        script = Path(tmp) / "page.mjs"
        script.write_text((HERE / "page.mjs").read_text().replace("../../../../isa", str(ROOT / "isa")).replace('design("fifo")', f"design({json.dumps(title)})"))
        try:
            got = subprocess.run(["node", str(script), BROWSER, f"http://127.0.0.1:{httpd.server_port}", tmp, *([PICTURES] if PICTURES else [])], capture_output=True, text=True, timeout=600)
        finally:
            httpd.shutdown()
            httpd.server_close()
        print(got.stdout)
        self.assertEqual(got.returncode, 0, got.stdout + got.stderr)


if __name__ == "__main__":
    PICTURES = sys.argv.pop(1) if sys.argv[1:] and not sys.argv[1].startswith("-") else None
    unittest.main()
