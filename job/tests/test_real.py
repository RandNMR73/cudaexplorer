"""python3 job/tests/test_real.py. Real jobs of several processes on this computer, with faults put in on purpose: job/examples/expected.json was written before the first run.
It needs clang or cc, takes about half a minute, and wants a computer that isn't busy."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
JOB = HERE.parent
sys.path[:0] = [str(JOB), str(JOB.parent / "perf")]
import job_answer as answer  # noqa: E402
import job_merge as merge  # noqa: E402
import job_part as part  # noqa: E402

WANT = json.loads((JOB / "examples/expected.json").read_text(encoding="utf-8"))["jobs"]
CC = shutil.which("clang") or shutil.which("cc")


class Real(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.room = tempfile.TemporaryDirectory()
        cls.at = Path(cls.room.name)
        if CC:
            subprocess.run([CC, "-O2", "-Wall", "-Wextra", "-Werror", f"-I{JOB}", f"-I{HERE}/tiny_mpi", str(JOB / "examples/heat.c"), str(JOB / "pmpi.c"), str(HERE / "tiny_mpi/tiny_mpi.c"), "-lm", "-o", str(cls.at / "heat")], check=True, timeout=120)

    @classmethod
    def tearDownClass(cls):
        cls.room.cleanup()

    def check(self, name, folder):
        want = WANT[name]
        if want.get("missing"):
            for r in want["missing"]:
                (folder / f"part_{r:05d}.joblog").unlink()
        files, bad = merge.gather(sorted(folder.glob("*.joblog")), folder / "parts")
        self.assertEqual(bad, [])
        job = merge.merge(files)
        found = answer.findings(job)
        late = [(f["ranks"][0], f["why"]) for f in found if f["id"] == "late"]
        print(f"{name}: {answer.headline(job, found)}", file=sys.stderr)
        self.assertFalse(job["made_up"])
        self.assertEqual((job["odd"], job["alone"]), (0, 0))
        self.assertEqual(late, [] if want["late"] is None else [(want["late"], want["why"])])
        self.assertEqual(part.ranks_in(job["missing"]), want.get("missing", []))

    def heat(self, name, *words):
        folder = self.at / name.replace(" ", "_")
        subprocess.run([str(self.at / "heat"), *words], check=True, timeout=120, env={**os.environ, "TINY_MPI_N": "4", "JOB_LOGS": str(folder)}, stdout=subprocess.DEVNULL)
        self.check(name, folder)

    def train(self, name, *words):
        folder = self.at / name.replace(" ", "_")
        subprocess.run([sys.executable, str(JOB / "examples/train.py"), str(folder), "--ranks", "4", *words], check=True, timeout=120, stdout=subprocess.DEVNULL)
        self.check(name, folder)

    @unittest.skipUnless(CC, "no C compiler")
    def test_heat(self):
        for name, words in (("heat healthy", ("60", "0", "0")), ("heat uneven", ("60", "2", "200")), ("heat slower", ("60", "1", "-200"))):
            with self.subTest(name):
                self.heat(name, *words)

    def test_train(self):
        for name, words in (("train healthy", ()), ("train input", ("--slow-input", "1")), ("train missing", ())):
            with self.subTest(name):
                self.train(name, *words)


if __name__ == "__main__":
    unittest.main()
