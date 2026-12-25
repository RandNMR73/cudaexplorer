"""python3 embedded/tests/test_page.py: the page in a narrow window, in a headless Chrome of its own. PICTURES=FOLDER keeps pictures."""
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
CHROME = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"


@unittest.skipUnless(Path(CHROME).exists() and shutil.which("node"), "needs Chrome and node")
class Narrow(unittest.TestCase):
    def test_the_page_stays_at_the_top(self):
        with tempfile.TemporaryDirectory() as tmp:
            os.environ["KERNEL_EXPLORER_HOME"] = tmp + "/home"
            sys.path.insert(0, str(ROOT / "cpu"))
            import server
            http, _ = server.make(0)
            threading.Thread(target=http.serve_forever, daemon=True).start()
            try:
                shots = os.environ.get("PICTURES")
                r = subprocess.run(["node", str(Path(__file__).with_name("page.mjs")), CHROME, f"http://127.0.0.1:{http.server_port}", tmp, *([shots] if shots else [])], capture_output=True, text=True, timeout=240)
            finally:
                http.shutdown()
                http.server_close()
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr[-1500:])


if __name__ == "__main__":
    unittest.main()
