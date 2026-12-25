"""How long threads stood ready without a core, against a program that knows it from its own clocks. python3 perf/whole/tests/test_line.py
Written before the first run: with one thread and with three for each core, the kernel's count as the answer shows it is within 5% of the threads' time of what the program says. The crowd stands in line for
at least 40% of its time, so an answer that always says 0 fails, and one thread for less than 25%, so an answer that always says "all of it" fails.
A thread that sleeps where the profiler can't see it, while one other or 24 others compute, which then stand in line and it doesn't: at least 80% can't be explained and less than 15% is the system's, whatever the others did.
(24 was added after the first version of the fix gave the sleeper what a single busy thread had waited, on a busy Mac.)"""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


@unittest.skipUnless(sys.platform == "darwin" and os.uname().machine == "arm64", "whole programs are watched on a Mac with an Apple chip")
class Line(unittest.TestCase):
    def ask(self, threads):
        """(the answer, [(seconds in line, seconds computed)] of its two runs by the program's clocks: alone, then watched)"""
        with tempfile.TemporaryDirectory() as tmp:
            r = self.why(tmp, "line", str(threads), "said")
            return r, [tuple(map(float, x.split())) for x in Path(f"{tmp}/said").read_text().splitlines()]

    def why(self, tmp, name, *args):
        subprocess.run(["clang", "-O2", "-g", "-w", str(ROOT / f"whole/planted/{name}.c"), "-o", f"{tmp}/{name}"], check=True)
        got = subprocess.run([sys.executable, str(ROOT / "cli.py"), "why", "--on", "cpu", "--json", "--run", f"./{name}", *args], cwd=tmp, env=dict(os.environ, KERNEL_EXPLORER_HOME=f"{tmp}/home"),
                             capture_output=True, text=True, timeout=120)
        self.assertEqual(got.returncode, 0, got.stderr[-2000:])
        return json.loads(got.stdout)

    def check(self, threads):
        r, said = self.ask(threads)
        self.assertEqual(len(said), 2)
        (line, ran), row = said[0], next(x for x in r["overheads"] if x["name"] == "waiting for a free core")
        ready = sum(c["share"] for c in r["causes"] if c["id"] == "system")
        print(f"  {threads} threads: in line {line:.3f} s of {line + ran:.3f} by the program's clocks, {row['seconds']:.3f} s in the answer, {r['metric']['value'] - (line + ran) / threads:.3f} s outside its clocks; system {ready:.1%}, unexplained {r['unexplained']:.1%}. {r['answer']}", file=sys.stderr)
        outside = max(0.0, r["metric"]["value"] - (line + ran) / threads)       # the program starts and ends outside its own clocks, and can stand in line there too: some ms on a quiet Mac
        self.assertGreater(row["seconds"], line - 0.05 * (line + ran))
        self.assertLess(row["seconds"], line + 0.05 * (line + ran) + outside)
        return line / (line + ran)

    def test_alone(self):
        for _ in range(4):                      # the answer must be right each time; that the true wait is short needs a moment in which the Mac has a core to spare
            if self.check(1) < 0.25:
                return
        self.skipTest("the Mac was so busy that one thread stood in line for a quarter of its time in each of 4 tries; the answers were right")

    def test_crowd(self):
        self.assertGreater(self.check(3 * os.cpu_count()), 0.4)

    def test_unseen_wait(self):
        for others in (1, 24):
            with self.subTest(others=others), tempfile.TemporaryDirectory() as tmp:
                r = self.why(tmp, "unseen_wait", str(others))
                system = sum(c["share"] for c in r["causes"] if c["id"] == "system")
                print(f"  a wait nobody sees, {others} busy: unexplained {r['unexplained']:.1%}, system {system:.1%}. {r['answer']}", file=sys.stderr)
                self.assertGreater(r["unexplained"], 0.8)
                self.assertLess(system, 0.15)
                self.assertNotIn("other programs had the cores", r["answer"])


if __name__ == "__main__":
    unittest.main()
