"""How long threads stood ready without a core, against a program that knows it from its own clocks. python3 perf/whole/tests/test_line.py
Written before the first run: with one thread and with three for each core, the kernel's count as the answer shows it is within 5% of the threads' time of what the program says. The crowd stands in line for
at least 40% of its time, so an answer that always says 0 fails, and one thread for less than 25%, so an answer that always says "all of it" fails.
A thread that sleeps where the profiler can't see it, while another one computes: at least 80% can't be explained and less than 15% is the system's, whatever the other thread did."""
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
        print(f"  {threads} threads: in line {line:.3f} s of {line + ran:.3f} by the program's clocks, {row['seconds']:.3f} s in the answer; system {ready:.1%}, unexplained {r['unexplained']:.1%}. {r['answer']}", file=sys.stderr)
        self.assertAlmostEqual(row["seconds"] / (line + ran), line / (line + ran), delta=0.05)
        return line / (line + ran)

    def test_alone(self):
        self.assertLess(self.check(1), 0.25)

    def test_crowd(self):
        self.assertGreater(self.check(3 * os.cpu_count()), 0.4)

    def test_unseen_wait(self):
        with tempfile.TemporaryDirectory() as tmp:
            r = self.why(tmp, "unseen_wait")
        print(f"  a wait nobody sees: unexplained {r['unexplained']:.1%}. {r['answer']}", file=sys.stderr)
        self.assertGreater(r["unexplained"], 0.8)
        self.assertLess(sum(c["share"] for c in r["causes"] if c["id"] == "system"), 0.15)
        self.assertNotIn("other programs had the cores", r["answer"])


if __name__ == "__main__":
    unittest.main()
