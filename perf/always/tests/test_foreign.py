"""Other profilers' files: every sample kept, two of them compared, weeks of them searched. python3 perf/always/tests/test_foreign.py
Expected answers, written before the first run: in the made-up stacks parse takes 60 of 100 samples before and 90 of 130 after, and nothing else changes."""
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SAVED = ROOT / "backends/trace/tests"
sys.path.insert(0, str(ROOT))
from always import changed, foreign  # noqa: E402
from always.store import Refused, Store  # noqa: E402

BEFORE = "main;parse;read 200\nmain;parse 400\nmain;render 400\n"
AFTER = "main;parse;read 200\nmain;parse 700\nmain;render 400\n"


class Foreign(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)

    def write(self, name, text):
        (self.tmp / name).write_text(text)
        return self.tmp / name

    def test_saved_ones(self):
        for name in ("go_hot.pb.gz", "node_hot.cpuprofile"):
            got = foreign.read(SAVED / name)
            whole = foreign.reader().read(SAVED / name, __import__("gzip").decompress((SAVED / name).read_bytes()) if name.endswith("gz") else (SAVED / name).read_bytes())
            self.assertAlmostEqual(sum(p[0] for p in got["paths"]) / 1e9, whole.total, places=4)
            self.assertEqual(got["samples"], whole.count)
            self.assertAlmostEqual(sum(got["spots"].values()) / 1e9, whole.total, places=4)

    def test_two_files(self):
        a, b = (foreign.piece(foreign.read(self.write(n, t), 10)) for n, t in (("a.folded", BEFORE), ("b.folded", AFTER)))
        d = changed.compare([a], [b])
        self.assertEqual(d["verdict"], "can't tell")
        first = d["functions"][0]
        self.assertEqual(first["name"], "parse")
        self.assertAlmostEqual(first["before"], 0.4)
        self.assertAlmostEqual(first["after"], 700 / 1300)
        self.assertFalse(any(f["sure"] for f in d["functions"]))
        self.assertIn("too few", " ".join(d["notes"]))

    def test_same_file(self):
        a = self.write("a.folded", BEFORE)
        d = changed.compare([foreign.piece(foreign.read(a, 10))], [foreign.piece(foreign.read(a, 10))])
        self.assertEqual(d["functions"], [])

    def test_history(self):
        with Store(self.tmp / "h.db") as s:
            old, new = [], []
            for i in range(8):
                f = self.write(f"{i}.folded", (BEFORE if i < 4 else AFTER).replace("400", str(400 + i)))
                os.utime(f, (1_780_000_000 + i * 86400,) * 2)
                (old if i < 4 else new).append(f)
            self.assertEqual(foreign.put(s, old, "server", "v1", each=10), (4, 0))
            self.assertEqual(foreign.put(s, new, "server", "v2", each=10), (4, 0))
            self.assertEqual(foreign.put(s, new, "server", "v2", each=10), (0, 4))
            sides = []
            for v in ("v1", "v2"):
                rows = s.pieces(version=v)
                for p, x in zip(rows, s.lines(rows)):
                    p["lines"] = x
                sides.append(rows)
            d = changed.compare(*sides)
            self.assertEqual(d["verdict"], "can't tell")                 # nothing says how much work each did
            self.assertIn("don't say how much work", d["why"])
            self.assertEqual([f["name"] for f in d["functions"] if f["sure"] and f["change"] > 0], ["parse"])
            self.assertEqual(s.functions("parse")[0]["all"], sum(p[0] for f in [*old, *new] for p in foreign.read(f, 10)["paths"] if any(x[0] == "parse" for x in p[3])))

    def test_refused(self):
        for text, each, said in ((BEFORE, None, "--each"), ("hello there\n", 10, "isn't a profile"), ("", 10, "")):
            with self.assertRaises(Refused) as e:
                foreign.read(self.write("x.folded", text), each)
            self.assertIn(said, str(e.exception))

    def test_command(self):
        a, b = self.write("a.speedscope.json", "{}"), SAVED / "go_hot.pb.gz"
        env = dict(os.environ, KERNEL_EXPLORER_HOME=str(self.tmp / "home"))

        def ask(*args):
            return subprocess.run([sys.executable, str(ROOT / "cli.py"), *map(str, args)], capture_output=True, text=True, env=env)
        got = ask("compare", b, b)
        self.assertEqual(got.returncode, 0, got.stderr)
        got = ask("history", "--read", b, "--program", "go", "--version", "1.2")
        self.assertIn("1 profiles put in", got.stdout)
        self.assertIn("1.2", ask("history", "--runs").stdout)
        got = ask("history", "--read", a)
        self.assertEqual(got.returncode, 1)
        self.assertNotIn("Traceback", got.stderr)


if __name__ == "__main__":
    unittest.main()
