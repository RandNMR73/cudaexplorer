"""A browser never outlives the test that started it, also when that test is killed: python3 isa/tests/test_drive.py"""
import os, pathlib, shutil, signal, subprocess, sys, tempfile, time, unittest

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1] / "lower/tests"))
from test_page import BROWSER  # noqa: E402


def running(profile):
    r = subprocess.run(["ps", "-Awwo", "command="], capture_output=True, text=True)
    return sum(f"--user-data-dir={profile} " in line + " " and "keep.sh" not in line for line in r.stdout.splitlines())


def gone(profile, seconds=20):
    end = time.time() + seconds
    while running(profile) and time.time() < end:
        time.sleep(.2)
    return not running(profile)


@unittest.skipUnless(BROWSER and shutil.which("node"), "needs Chrome or a relative, and Node")
class Leftovers(unittest.TestCase):
    def test_a_killed_test_leaves_no_browser(self):
        with tempfile.TemporaryDirectory(prefix="drive-") as tmp:
            t = subprocess.Popen(["node", "--input-type=module", "-", BROWSER, "http://127.0.0.1:9", tmp], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, cwd=HERE)
            t.stdin.write(f"await import({str(HERE / 'drive.mjs')!r}); console.log('up'); setInterval(() => 0, 1000);")
            t.stdin.close()
            self.assertEqual(t.stdout.readline().strip(), "up")
            self.assertGreater(running(f"{tmp}/profile"), 0)
            t.send_signal(signal.SIGKILL)
            t.wait()
            t.stdout.close()
            self.assertTrue(gone(f"{tmp}/profile"), "the browser still runs")


@unittest.skipUnless(os.name == "posix", "needs a shell")
class Keeper(unittest.TestCase):
    def test_it_ends_only_what_has_exactly_this_profile(self):
        start = lambda profile: subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)", f"--user-data-dir={profile}", "about:blank"])
        mine, longer, like = start("/tmp/keep.test+1/profile"), start("/tmp/keep.test+1/profile-2"), start("/tmp/keepXtest+1/profile")
        try:
            time.sleep(.5)
            k = subprocess.Popen([str(HERE / "keep.sh"), "/tmp/keep.test+1/profile"], stdin=subprocess.PIPE)
            time.sleep(1)
            self.assertIsNone(mine.poll(), "ended while the test still runs")
            k.stdin.close()
            self.assertEqual(k.wait(20), 0)
            self.assertIsNotNone(mine.wait(5))
            self.assertIsNone(longer.poll())
            self.assertIsNone(like.poll())
        finally:
            for p in (mine, longer, like):
                p.kill()
                p.wait()


if __name__ == "__main__":
    unittest.main()
