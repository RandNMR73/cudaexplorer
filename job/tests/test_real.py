"""python3 job/tests/test_real.py. Real jobs of several processes on this computer, with faults put in on purpose: job/examples/expected.json was written before the first run.
It needs clang or cc, takes about half a minute, and wants a computer that isn't busy."""
from __future__ import annotations

import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
JOB = HERE.parent
sys.path[:0] = [str(JOB), str(JOB.parent / "perf")]
import job_answer as answer  # noqa: E402
import job_merge as merge  # noqa: E402
import job_part as part  # noqa: E402
import mark  # noqa: E402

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
        times = [x[2] for f in folder.glob("*.joblog") for x in map(json.loads, f.read_text().splitlines()[1:]) if x[0] == "c"]
        self.assertTrue(any(t % 1000 for t in times), "the recorder's clock counts whole microseconds only")
        self.assertLess(abs(max(times) - mark.now()), 60e9, "the recorder's clock isn't the one job/mark.py uses")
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

    def ends(self, argv, seconds, all_of_it=True, **env):
        """The program's exit code, when it and everything it started end in time. Nothing is left running either way."""
        p = subprocess.Popen(argv, start_new_session=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, env={**os.environ, "TINY_MPI_N": "4", "JOB_LOGS": str(self.at / "ends"), **env})
        try:
            code = p.wait(seconds)
            for _ in range(100 if all_of_it else 0):
                try:
                    os.killpg(p.pid, 0)
                except (ProcessLookupError, PermissionError):
                    return code
                time.sleep(0.1)
            if all_of_it:
                self.fail(f"{argv} left processes behind")
            return code
        except subprocess.TimeoutExpired:
            self.fail(f"{argv} hung for {seconds} s")
        finally:
            try:
                os.killpg(p.pid, signal.SIGKILL)
            except (ProcessLookupError, PermissionError):
                pass

    @unittest.skipUnless(CC, "no C compiler")
    def test_never_hangs(self):
        heat = str(self.at / "heat")
        with self.subTest("the shell gives rank 0 a child that isn't its own, as it does with the reader of a pipe"):       # hung for hours on 2026-12-25
            self.assertEqual(self.ends(["/bin/sh", "-c", f"sleep 60 & exec '{heat}' 5 0 0"], 20, all_of_it=False), 0)
        with self.subTest("the recorder can't write its logs"):
            self.assertEqual(self.ends([heat, "5", "0", "0"], 20, JOB_LOGS="/nowhere/at/all"), 0)
        with self.subTest("a rank dies"):
            p = subprocess.Popen([heat, "10000000", "0", "0"], start_new_session=True, stdout=subprocess.DEVNULL, env={**os.environ, "TINY_MPI_N": "4", "TINY_MPI_SECONDS": "4", "JOB_LOGS": str(self.at / "dies")})
            time.sleep(1)
            child = subprocess.run(["pgrep", "-P", str(p.pid)], capture_output=True, text=True, timeout=10).stdout.split()
            self.assertEqual(len(child), 3)
            os.kill(int(child[0]), signal.SIGKILL)
            self.assertLess(p.wait(20), 0)

    def test_train(self):
        for name, words in (("train healthy", ()), ("train input", ("--slow-input", "1")), ("train missing", ())):
            with self.subTest(name):
                self.train(name, *words)


if __name__ == "__main__":
    unittest.main()
