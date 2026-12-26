"""A window of a longer run: only what happened in it, whatever began before it or ended after it, and the program left to itself. python3 perf/whole/tests/test_window.py
The answers are in planted/window/answers.json, written before the first run."""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
import attempts  # noqa: E402

HERE = ROOT / "whole/planted/window"
CASES = json.loads((HERE / "answers.json").read_text())["cases"]


@unittest.skipUnless(sys.platform == "darwin" and os.uname().machine == "arm64", "whole programs are watched on a Mac with an Apple chip")
class Window(unittest.TestCase):
    def test_planted(self):
        with tempfile.TemporaryDirectory() as tmp:
            subprocess.run(["clang", "-O2", "-g", "-w", str(HERE / "workers.c"), "-o", f"{tmp}/workers"], check=True)
            for f in HERE.glob("*.py"):
                (Path(tmp) / f.name).write_text(f.read_text())
            env = dict(os.environ, KERNEL_EXPLORER_HOME=f"{tmp}/home")
            for case in CASES:
                with self.subTest(run=case["run"], window=case["window"]):
                    a, b = case["window"]
                    got = subprocess.run([sys.executable, str(ROOT / "cli.py"), "why", "--on", "cpu", "--window", f"{a}:{b}", "--json", "--run", *case["run"]], cwd=tmp, env=env, capture_output=True, text=True, timeout=300)
                    if "refused" in case:
                        self.assertEqual(got.returncode, 1)
                        self.assertIn(case["refused"], " ".join(got.stderr.split()))
                        continue
                    self.assertTrue(got.stdout, got.stderr[-2000:])
                    r = json.loads(got.stdout)
                    if case["code"] is not None:
                        self.assertEqual(got.returncode, case["code"], got.stderr[-600:])
                    own = attempts.fixable(r)               # on a busy Mac other programs have the cores for much of the time: the answers are about the program's own
                    free = 1 - sum(x["share"] for x in own["aside"])
                    r["causes"] = [{**c, "share": c["share"] / free} for c in own["causes"]]
                    top = max(r["causes"], key=lambda c: c["share"])
                    self.assertEqual(top["id"], case["main"], [(c["id"], round(c["share"], 2), c["evidence"]) for c in r["causes"]])
                    self.assertGreaterEqual(top["share"], case["at_least"])
                    self.assertAlmostEqual(r["metric"]["value"], b - a, delta=0.35)
                    self.assertLess(r["unexplained"], 0.1)
                    names = [(x.get("function") or "").split(".")[0] for x in r["lines"] if x["share"] > 0.02]      # load.<locals>.<genexpr> is in load
                    if case["line_in"]:
                        self.assertIn(case["line_in"], names)
                    self.assertFalse(set(names) & set(case["not_in"]), names)

    def test_energy(self):
        """Works for 2 s, rests for 2 s. Written first: the window in the rest has under a tenth of the energy of the one in the work, so what came before a window isn't in it; and the lines
        hold no more than the total."""
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "rest.py").write_text("import time\ndef work():\n    t = time.time()\n    while time.time() - t < 2:\n        sum(range(2000))\nwork()\ntime.sleep(2)\n")
            joules = []
            for window in ("0.5:1.5", "2.6:3.6"):
                got = subprocess.run([sys.executable, str(ROOT / "cli.py"), "why", "--on", "cpu", "--window", window, "--json", "--run", "python3", "rest.py"], cwd=tmp, env=dict(os.environ, KERNEL_EXPLORER_HOME=f"{tmp}/home"),
                                     capture_output=True, text=True, timeout=120)
                self.assertEqual(got.returncode, 0, got.stderr[-2000:])
                r = json.loads(got.stdout)
                stood = next(x["seconds"] for x in r["overheads"] if x["name"] == "waiting for a free core")
                self.assertLess(stood, 1 - (0.5 if window[0] == "0" and os.getloadavg()[0] < os.cpu_count() else 0))      # a thread that runs isn't waiting for a core
                e = r["energy"]
                self.assertLessEqual(sum(x["joules"] for x in e.get("lines", [])), e["joules"] * 1.001)
                self.assertLessEqual(sum(x["joules"] for x in e.get("causes", [])), e["joules"] * 1.001)
                joules.append(e["joules"])
            print("  joules in the work and in the rest:", joules, file=sys.stderr)
            self.assertGreater(joules[0], 0)
            self.assertLess(joules[1], 0.1 * joules[0], joules)


if __name__ == "__main__":
    unittest.main()
