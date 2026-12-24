"""The chip designer's page, in a real browser with a profile of its own, against a server of its own. Needs Chrome, node and Verilator.

    python3 chip/tests/test_page.py              about a minute, more the first time
    python3 chip/tests/test_page.py FOLDER       keeps the pictures there
"""
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
BROWSER = next((p for p in ("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome", "/Applications/Brave Browser.app/Contents/MacOS/Brave Browser",
                            shutil.which("google-chrome") or "", shutil.which("chromium") or "") if p and Path(p).exists()), None)
PICTURES = None


@unittest.skipUnless(BROWSER and shutil.which("node") and (shutil.which("verilator") or Path("/opt/homebrew/bin/verilator").exists()), "Needs Chrome, node and Verilator.")
class Page(unittest.TestCase):
    def test_the_page(self):
        with tempfile.TemporaryDirectory(prefix="chip-page-", ignore_cleanup_errors=True) as tmp:
            os.environ.setdefault("KERNEL_EXPLORER_HOME", tmp)          # never the user's own state
            sys.path.insert(0, str(ROOT / "cpu"))
            import server
            httpd, _ = server.make(0)
            threading.Thread(target=httpd.serve_forever, daemon=True).start()
            try:
                got = subprocess.run(["node", str(Path(__file__).with_name("page.mjs")), BROWSER, f"http://127.0.0.1:{httpd.server_port}", tmp, *([PICTURES] if PICTURES else [])],
                                     capture_output=True, text=True, timeout=900)
            finally:
                httpd.shutdown()
                httpd.server_close()
            print(got.stdout)
            self.assertEqual(got.returncode, 0, got.stdout + got.stderr)


if __name__ == "__main__":
    PICTURES = sys.argv.pop(1) if sys.argv[1:] and not sys.argv[1].startswith("-") else None
    unittest.main()
