"""The history: nothing lost, nothing counted twice, any order the same, and small. python3 perf/always/tests/test_store.py [thousands]
With the word `thousands` it also fills a history with 5000 runs and times searches in it."""
import itertools
import json
import os
import random
import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from always.store import LINES, Refused, Store, program_of  # noqa: E402

SAID = json.loads((ROOT / "always/planted/answers.json").read_text())["history"]
MANY = "thousands" in sys.argv


def frame(n):
    return (f"function_{n}", f"/planted/file_{n % 40}.c", 10 + n % 7, "own" if n % 3 else "library")


def profile(r, stacks=40, functions=300):
    """A made-up profile with a few hot paths, as real ones have."""
    out = []
    for i in range(stacks):
        deep = r.randint(3, 14)
        path = [frame(0)] + [frame((i * 7 + j * j) % functions) for j in range(deep)]
        out.append((r.randint(1, 10_000_000 // (i + 1)), r.randint(0, 100_000), r.randint(1, 50), path))
    return out


def spots(paths):
    out = {}
    for u, s, _, p in paths:
        out[p[-1]] = out.get(p[-1], 0) + u + s
    return out


def everything(store):
    """All that a store says, without its own numbers."""
    names = dict(store.db.execute("SELECT id, name FROM owner"))
    pieces = store.pieces()
    lines = store.lines(pieces)
    return (sorted((names[p["owner"]], p["run"], p["slot"], p["start"], p["program"], p["version"], json.dumps(p["amounts"], sort_keys=True), json.dumps(p["facts"], sort_keys=True),
                    sorted((x or {}).items())) for p, x in zip(pieces, lines)), sorted(store.tree().items()))


class History(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)

    def store(self, name="a", **more):
        s = Store(self.tmp / f"{name}.db", **more)
        self.addCleanup(s.close)
        return s

    def fill(self, s, seed, runs=30, start=1_700_000_000, step=1800):
        r, whole = random.Random(seed), 0
        for i in range(runs):
            paths = profile(r)
            whole += sum(u + k for u, k, _, _ in paths)
            s.put(f"run-{seed}-{i}", start + i * step, "app", f"v{i % 3}", {"size": i % 2}, {"seconds": 10 ** 9, "instructions": r.randint(1, 10 ** 12)}, {"exit": 0}, paths, spots(paths), key=f"{seed}-{i}")
        return whole

    def test_sums_stay(self):
        s = self.store()
        whole = self.fill(s, 1)
        self.assertEqual(sum(u + k for u, k, _ in s.tree().values()), whole)
        before = everything(s)
        got = s.thin(now=1_700_000_000 + 40 * 86400)
        self.assertGreater(got["hours merged"], 0)
        self.assertEqual({b for b, in s.db.execute("SELECT level FROM bucket")}, {2})
        self.assertEqual(everything(s), before)                         # wider in time, and otherwise the same

    def test_twice(self):
        s = self.store()
        self.fill(s, 1, 5)
        before = everything(s)
        self.fill(s, 1, 5)                                              # the same parts by the same names
        self.assertEqual(everything(s), before)

    def test_long_run(self):
        """A server recorded for five hours is five pieces, one of each hour."""
        s = self.store()
        for m in range(300):
            s.put("server", 1_700_000_000 + 60 * m, "server", "v1", {}, {"seconds": 60 * 10 ** 9, "work": 7})
        rows = s.pieces(program="server")
        self.assertEqual([(p["slot"], p["amounts"]["work"]) for p in rows], [(i, 420) for i in range(5)])

    def test_any_order(self):
        """Three computers, one of them seen twice at different times, one by way of another: every order gives the same."""
        a, b, c = (self.store(n) for n in "abc")
        files = []

        def give(s, name):
            s.give(self.tmp / name)
            files.append(self.tmp / name)
        self.fill(a, 1, 4)
        give(a, "a1")
        self.fill(a, 2, 3)
        a.thin(now=1_700_000_000 + 40 * 86400)
        give(a, "a2")
        self.fill(b, 3, 4)
        b.take(files[0])
        give(b, "b1")
        self.fill(c, 4, 2)
        give(c, "c1")
        seen = []
        for i, order in enumerate(itertools.permutations(files)):
            t = self.store(f"t{i}")
            for f in order:
                t.take(f)
            t.take(order[0])
            seen.append(everything(t))
        self.assertEqual(len(seen), 24)
        self.assertTrue(all(x == seen[0] for x in seen))
        self.assertEqual(len(seen[0][0]), 4 + 3 + 4 + 2)

    def test_one_settled_look(self):
        """300 looks at a program that calls the kernel all the time: 299 of them seem to have just begun, one doesn't. That one can't stand for more than its gap and chance."""
        from always.windows import COUNTS, Window
        for settled, most in ((1, 4 * 20e6 / 6e9), (100, 1.31 / 3)):
            w = Window.__new__(Window)
            none, ms = dict.fromkeys(COUNTS, 0), 1_000_000
            w.first, w.last, w.ours_first, w.ours_last = none, dict(none, user=6000 * ms), none, none
            w.before, w.start, w.end, w.planned, w.looks, w.switches, w.images = (0, 0), 0, 6000 * ms, 6000 * ms, 300, 0, []
            n = 300 - settled
            w.stacks = [(n * 20 * ms, 0, n, ((1,), ())), (settled * 20 * ms, 0, settled, ((2,), ()))]
            w.fresh = [n * 20 * ms, 0]
            self.assertEqual(w.scale(), 0)
            got = [u + s for u, s, _, _ in w.stacks]
            self.assertAlmostEqual(sum(got), 6000 * ms, delta=9)
            self.assertLessEqual(got[1] / sum(got), most)

    def test_torn(self):
        s, t = self.store(), self.store("t")
        self.fill(s, 1, 3)
        s.give(self.tmp / "g")
        raw = (self.tmp / "g").read_bytes()
        (self.tmp / "torn").write_bytes(raw[:len(raw) // 2])
        (self.tmp / "other").write_bytes(b"hello")
        self.fill(t, 9, 2)
        before = everything(t)
        for f in ("torn", "other", "none"):
            with self.assertRaises(Refused):
                t.take(self.tmp / f)
        self.assertEqual(everything(t), before)

    def test_limit(self):
        s, runs = self.store(), 5000 if MANY else 1200
        self.fill(s, 5, runs)
        s.limit = 4 << 20 if MANY else 1 << 20
        self.assertGreater(s.size(), 1.3 * s.limit)                     # else this tests nothing
        s.thin(now=1_700_000_000)
        self.assertLessEqual(s.size(), s.limit)
        self.assertLessEqual(s.path.stat().st_size, s.limit * 1.5)
        newest = s.pieces()[-1]
        self.assertEqual(newest["run"], f"run-5-{runs - 1}")
        self.assertTrue(s.lines([newest])[0])

    def test_search(self):
        s = self.store()
        self.fill(s, 1, 12)
        self.assertEqual(len(s.pieces(program="AP")), 12)
        self.assertEqual({p["version"] for p in s.pieces(version="v1")}, {"v1"})
        self.assertEqual({p["labels"]["size"] for p in s.pieces(labels={"size": 1})}, {"1"})
        self.assertEqual(len(s.pieces(since=1_700_000_000 + 1800 * 6)), 6)
        self.assertEqual(len(s.pieces(until=1_700_000_000 + 1800 * 6)), 6)
        self.assertEqual(s.pieces(program="nothing"), [])
        some = frame(0)[0]
        self.assertEqual(s.functions(some)[0]["name"], some)

    def test_search_a_caller(self):
        """`serve` only calls `work` and never takes a sample itself. It must be found, in its own version and time only."""
        s, day = self.store(), 1_780_012_800
        serve, work = ("serve", "/planted/a.c", 1, "own"), ("work", "/planted/a.c", 2, "own")
        for run, start, version, path in (("with", day, "v1", [serve, work]), ("later", day + 7200, "v1", [work]), ("other", day, "v2", [work])):
            s.put(run, start, "app", version, {}, {}, {}, [(1000, 0, 1, path)], {work: 1000})
        self.assertEqual([p["run"] for p in s.pieces(function="serve")], ["with"])
        self.assertEqual(sorted(p["run"] for p in s.pieces(function="work")), ["later", "other", "with"])
        self.assertEqual(s.pieces(function="nothing"), [])

    def test_lines_kept(self):
        s = self.store()
        s.put("r", 1_700_000_000, "p", spots={frame(i) + () if i < 300 else frame(i): 1000 - i for i in range(250)})
        got = s.lines(s.pieces())[0]
        self.assertEqual(len(got), LINES + 1)
        self.assertEqual(sum(got.values()), sum(1000 - i for i in range(250)))

    def test_program(self):
        for command, name in ((["python3", "-u", "a/train.py", "--n", "3"], "train.py"), (["/x/server", "a.py"], "server"), (["python3", "-m", "http.server"], "http.server"), (["node", "app.js"], "app.js"), (["bash", "-c", "x"], "bash")):
            self.assertEqual(program_of(command), name)

    @unittest.skipUnless(MANY, "takes a minute: add the word thousands")
    def test_thousands(self):
        s = self.store()
        t0 = time.time()
        self.fill(s, 6, SAID["runs"], start=int(time.time()) - SAID["runs"] * 600, step=600)
        t1 = time.time()
        s.thin()
        size = s.path.stat().st_size / 1e6
        print(f"  {SAID['runs']} runs: {size:.1f} MB, {(t1 - t0) / SAID['runs'] * 1e3:.1f} ms to add each, {time.time() - t1:.1f} s to thin", file=sys.stderr)
        self.assertLessEqual(size, SAID["size at most MB"])
        for name, f in (("versions", lambda: s.series_list()), ("runs of a version in a week", lambda: s.pieces(version="v1", since=time.time() - 7 * 86400)), ("runs with a function", lambda: s.pieces(function="function_7", limit=100)),
                        ("functions over all time", lambda: s.functions()), ("functions of a day", lambda: s.functions(since=time.time() - 86400))):
            t = time.time()
            n = len(f())
            took = time.time() - t
            print(f"  search, {name}: {took:.3f} s, {n} found", file=sys.stderr)
            self.assertLessEqual(took, SAID["a search takes at most s"], name)
            self.assertGreater(n, 0, name)


if __name__ == "__main__":
    unittest.main(argv=[x for x in sys.argv if x != "thousands"])
