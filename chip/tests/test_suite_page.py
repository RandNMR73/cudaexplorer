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

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path[:0] = [str(ROOT / "chip"), str(ROOT / "cpu"), str(HERE)]
from test_page import BROWSER  # noqa: E402

PICTURES = None


class Page(unittest.TestCase):
    @unittest.skipUnless(BROWSER and shutil.which("node"), "Needs Chrome and node.")
    def test_the_page(self):
        with tempfile.TemporaryDirectory(prefix="suite-page-", ignore_cleanup_errors=True) as tmp:
            os.environ["KERNEL_EXPLORER_HOME"] = tmp + "/home"          # never the user's own list of designs
            import server
            from chipsuite import folder, verilator
            if not verilator.tool().path:
                self.skipTest("Needs Verilator 5.")
            for name in ("thermostat", "arbiter"):
                shutil.copytree(HERE / "planted" / name, Path(tmp) / "designs" / name)
                folder.add(Path(tmp).resolve() / "designs" / name)
            httpd, _ = server.make(0)
            threading.Thread(target=httpd.serve_forever, daemon=True).start()
            try:
                got = subprocess.run(["node", str(HERE / "suite.mjs"), BROWSER, f"http://127.0.0.1:{httpd.server_port}", tmp, tmp + "/designs", *([PICTURES] if PICTURES else [])],
                                     capture_output=True, text=True, timeout=600)
            finally:
                httpd.shutdown()
                httpd.server_close()
            print(got.stdout)
            self.assertEqual(got.returncode, 0, got.stdout + got.stderr)


if __name__ == "__main__":
    PICTURES = sys.argv.pop(1) if sys.argv[1:] and not sys.argv[1].startswith("-") else None
    unittest.main()
