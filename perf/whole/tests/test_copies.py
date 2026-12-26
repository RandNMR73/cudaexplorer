"""Copies from memory to memory, in programs whose copied bytes are known by hand: python3 perf/whole/tests/test_copies.py

The parts that need a Mac with an Apple chip and clang are skipped elsewhere. It takes a few seconds and no quiet machine: bytes and counts don't depend on the load.
"""
import shutil
import subprocess
import sys
import tempfile
import unittest
from collections import Counter
from pathlib import Path
from types import SimpleNamespace as Some

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
import backends  # noqa: E402
import record  # noqa: E402

READY = backends.load("cpu").ready().ok
from whole import advice, copies  # noqa: E402

MB = 1 << 20
CPP = """#include <vector>
#include <cstring>
#include <cstdio>
__attribute__((noinline)) double first(std::vector<double> v) { return v[0]; }
__attribute__((noinline)) double same(const std::vector<double> &v) { return v[1]; }
int main() {
    std::vector<double> v(1 << 17, 1.0);
    double s = 0;
    for (int i = 0; i < 200; i++)
        s += first(v);
    for (int i = 0; i < 200; i++)
        s += same(v);
    static char a[100], b[100];
    for (int i = 0; i < 100000; i++) { memcpy(a, b, sizeof a); s += a[i % 100]; __asm__ volatile("" ::: "memory"); }
    printf("%f\\n", s);
}
"""
PY = """data = bytes(1 << 20)
total = 0
for i in range(200):
    total += len(data[1:])
view = memoryview(data)
for i in range(200):
    total += len(view[1:])
print(total)
"""


def many(n, spent, size, stack):
    return Some(n=n, spent=spent, bytes=size, stack=stack)


class Said(unittest.TestCase):
    def setUp(self):
        self.lines = {1: ("/x/a.py", 4, "f"), 2: ("/x/b.cpp", 9, "g")}
        p = Some(copies={7: [many(10, 0.3, 10 * MB, 1), many(5, 0.1, 5 * MB, 1), many(2, 0.05, 2 * MB, 2)], 8: [many(1, 0.001, 4096, 3)]})
        self.rows = copies.by_line(Some(all=[p]), lambda p, s: self.lines.get(s))

    def test_an_amount_just_under_a_unit_is_said_in_it(self):
        self.assertEqual([copies.amount(n) for n in (4096, 1000 * 1024, MB - 1, MB, 3 * MB - 1, 1024 * MB - 1)], ["4 KB", "1,000 KB", "1 MB", "1 MB", "3 MB", "1 GB"])

    def test_adding_up(self):
        self.assertEqual([(r[0] and r[0][:2], r[1], r[3]) for r in self.rows], [(("/x/a.py", 4), 15, 15 * MB), (("/x/b.cpp", 9), 2, 2 * MB), (None, 1, 4096)])
        o = copies.overhead(self.rows, advice.row)
        self.assertEqual((o["count"], o["file"], o["line"], o["blocking"]), (18, "/x/a.py", 4, None))
        self.assertIn("a.py:4 15 MB, b.cpp:9 2 MB", o["why"])
        self.assertIn("no copy of 4 KB", copies.overhead([], advice.row)["why"])

    def test_advice_only_where_it_costs(self):
        at = {("overhead", "x"): Counter({("/x/a.py", 4): 0.5}), ("compute", "y"): Counter({("/x/b.cpp", 9): 0.2, ("/x/a.py", 4): 0.1})}
        got = copies.advise(self.rows, at, 1.0)
        self.assertEqual([(a["cause"], a["at_most"]) for a in got], [("overhead", 0.4), ("compute", 0.05)])
        self.assertIn("memoryview", got[0]["try"])
        self.assertIn("reference", got[1]["try"])
        self.assertEqual(len(copies.advise(self.rows, at, 5.0)), 1)                 # 0.05 of 5 seconds isn't worth a word
        self.assertEqual(copies.advise(self.rows, {}, 1.0), [])                    # no cause to put it under


@unittest.skipUnless(READY, "needs a Mac with an Apple chip and clang")
class Seen(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(shutil.rmtree, self.tmp)

    def why(self, *command):
        rec = backends.why(backends.Request(Path(command[0]), command=tuple(map(str, command))), "cpu")
        flame = rec.pop("flame")
        self.assertEqual(record.problems(rec), [])
        o = next(o for o in rec["overheads"] if o["name"] == copies.NAME)
        return rec, flame, o

    def test_a_vector_passed_by_value(self):
        (self.tmp / "v.cpp").write_text(CPP)
        subprocess.run(["clang++", "-std=c++17", "-g", "-O2", "v.cpp", "-o", "v"], cwd=self.tmp, check=True)
        rec, flame, o = self.why(self.tmp / "v")
        # 200 copies of 1 MB, and none for the reference, the 100-byte copies or the start
        self.assertEqual((o["count"], Path(o["file"]).name, o["line"]), (200, "v.cpp", 10), o)
        width = next(w for w in flame["widths"] if w["id"] == "copied")
        self.assertEqual(width["total"], 200 * MB)

    def test_a_slice_of_bytes(self):
        (self.tmp / "s.py").write_text(PY)
        rec, flame, o = self.why(sys.executable, self.tmp / "s.py")
        self.assertEqual((Path(o["file"]).name, o["line"]), ("s.py", 4), o)
        rows = [w for w in flame["widths"] if w["id"] == "copied"][0]["values"]
        names = [[flame["frames"][i][:3] for i in flame["stacks"][s]] for s, _, _ in rows]
        mine = sum(v for (s, v, _), p in zip(rows, names) if any(f[2] == 4 and f[1].endswith("s.py") for f in p))
        self.assertEqual(mine, 200 * (MB - 1))
        self.assertEqual(sum(v for (s, v, _), p in zip(rows, names) if any(f[2] == 7 and f[1].endswith("s.py") for f in p)), 0)

    def test_a_librarys_copies_are_on_the_lines_that_asked(self):
        (self.tmp / "site-packages").mkdir()
        (self.tmp / "site-packages/helper.py").write_text("def tail(b): return b[1:]\n")
        (self.tmp / "two.py").write_text("import sys\nsys.path.insert(0, sys.argv[1])\nimport helper\nsmall, big = bytes(1 << 20), bytes(3 << 20)\nfor i in range(100):\n    helper.tail(small)\n    helper.tail(big)\n")
        rec, flame, o = self.why(sys.executable, self.tmp / "two.py", self.tmp / "site-packages")
        self.assertEqual((Path(o["file"]).name, o["line"]), ("two.py", 7), o)
        got = Counter()
        for s, v, _ in next(w for w in flame["widths"] if w["id"] == "copied")["values"]:
            for line in {f[2] for f in (flame["frames"][i] for i in flame["stacks"][s]) if f[1].endswith("two.py") and f[2] in (6, 7)}:
                got[line] += v
        self.assertEqual(got, {6: 100 * (MB - 1), 7: 100 * (3 * MB - 1)})


if __name__ == "__main__":
    unittest.main()
