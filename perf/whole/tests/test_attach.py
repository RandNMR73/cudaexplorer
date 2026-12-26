"""Looking at a program that is running already. python3 perf/whole/tests/test_attach.py
The expected answers were written before the first run."""
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
HERE = ROOT / "whole/planted/window"
sys.path.insert(0, str(ROOT))
import backends  # noqa: E402
import flame  # noqa: E402
import record as rules  # noqa: E402
from whole import attach  # noqa: E402

TREE = (HERE / "tree.txt").read_text()
MAC = sys.platform == "darwin" and os.uname().machine == "arm64"


def ask(seconds):
    return backends.Request(path=None, function=None, target=None, inputs={}, threads=None, may_spend=False, command=("x",), options={"attach": (100, seconds)})


class Written(unittest.TestCase):
    """The planted tree: thread 2 has 90 looks: 20 asleep, 10 in memmove, 50 in heavy itself, 10 in work itself. Over 0.9 s the kernel saw 0.6 s on a core and 0.1 s ready without one."""

    def test_counts(self):
        threads, images = attach.parse(TREE)
        self.assertEqual([sum(n for n, _ in rows) for _, rows in threads], [90, 90, 90])
        own = {p[-1][0]: n for n, p in threads[1][1]}
        self.assertEqual(own, {"work(int, char*)": 10, "heavy": 50, "memmove": 10, "__semwait_signal": 20})
        self.assertEqual(images["dyld"], "/usr/lib/dyld")

    @unittest.skipUnless(MAC, "names the chip")
    def test_record(self):
        zero = dict.fromkeys(("user", "system", "ready", "instructions", "cycles", "began"), 0)
        got = attach.record(ask(0.9), 100, TREE, zero, {**zero, "user": 0.6, "ready": 0.1, "instructions": 30, "cycles": 10}, 0.95, 1.0)
        drawn = got.pop("flame")
        self.assertEqual(rules.problems(got), [])
        self.assertEqual(flame.problems(drawn), [])
        share = {c["id"]: c["share"] for c in got["causes"]}
        self.assertAlmostEqual(share["compute"], 70 / 90 * 6 / 7)           # busy or ready 70 of 90 looks; 6 of 7 parts of that on a core
        self.assertAlmostEqual(share["system"], 70 / 90 / 7)
        self.assertAlmostEqual(share["waiting"], 20 / 90)
        self.assertIn("heavy", got["answer"])
        self.assertAlmostEqual(sum(v for _, v, _ in flame.width(drawn, "busy")["values"]), 0.6, places=5)
        self.assertAlmostEqual(sum(v for _, v, _ in flame.width(drawn, "time")["values"]), 0.9, places=5)


@unittest.skipUnless(MAC, "/usr/bin/sample is macOS's")
class Running(unittest.TestCase):
    def look(self, *args):
        return subprocess.run([sys.executable, str(ROOT / "cli.py"), "why", *args, "--json"], capture_output=True, text=True, env=dict(os.environ, KERNEL_EXPLORER_HOME=self.home), timeout=120)

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.home = f"{self.tmp.name}/home"

    def start(self, *command):
        p = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        self.addCleanup(lambda: (p.poll() is None and p.kill(), p.wait(), p.stdout.close()))
        time.sleep(1)
        return p

    def test_works(self):
        subprocess.run(["clang", "-O2", "-g", "-w", str(HERE / "workers.c"), "-o", f"{self.tmp.name}/workers"], check=True)
        p = self.start(f"{self.tmp.name}/workers")
        got = self.look("--pid", str(p.pid), "--for", "1")
        self.assertEqual(got.returncode, 0, got.stderr)
        r = json.loads(got.stdout)
        self.assertIn("heavy", r["answer"])
        self.assertEqual(Path(r["lines"][0]["file"]).name, "workers.c")
        self.assertEqual({c["id"] for c in r["causes"]} - {"compute", "system"}, set())
        self.assertEqual((p.wait(60), p.stdout.read()), (0, b"done\n"))          # it went on as if nobody had looked

    def test_rests(self):
        p = self.start("/bin/sleep", "20")                                          # Apple's own, which no library gets into
        r = json.loads(self.look("--pid", str(p.pid), "--for", "1").stdout)
        self.assertIn("rested", r["answer"])
        self.assertEqual([c["id"] for c in r["causes"]], ["waiting"])

    def test_refused(self):
        p = self.start("/usr/bin/true")
        p.wait()
        for pid, said in ((p.pid, "There is no process"), (os.getppid() if os.getppid() == 1 else 0, "should be the number"), ("x", "should be the number")):
            got = self.look("--pid", str(pid))
            self.assertNotEqual(got.returncode, 0)
            self.assertIn(said, " ".join(got.stderr.split()))


if __name__ == "__main__":
    unittest.main()
