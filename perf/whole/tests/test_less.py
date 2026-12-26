"""What a slow line of Python shows by itself, and what only looks like it: python3 perf/whole/tests/test_less.py"""
import sys
import tempfile
import unittest
from collections import Counter
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from whole import advice, less, names, others  # noqa: E402

WORK = "running Python code in the interpreter"


def said(source):
    """The hint for the line marked HOT."""
    return less.look(source, next(i for i, l in enumerate(source.splitlines(), 1) if "HOT" in l))


class Less(unittest.TestCase):
    def yes(self, words, *sources):
        for s in sources:
            self.assertIn(words, said(s) or "nothing", s)

    def no(self, *sources):
        for s in sources:
            self.assertIsNone(said(s), s)

    def test_a_search_through_a_list(self):
        self.yes("If b is a list", "def f(a, b):\n for w in a:\n  if w in b: n = 1 # HOT\n",
                 "b = open('x').read().split()\nfor w in a:\n  if w not in b: pass # HOT\n",
                 "def f(a, b):\n return [w for w in a if w in b] # HOT\n",
                 "def f(a, b):\n return sum(w in b for w in a) # HOT\n",
                 "def f(a, b):\n while next(a) in b: pass # HOT\n")
        self.yes("If self.seen is a list", "class A:\n def __init__(self): self.seen = []\n def f(self, a):\n  for w in a:\n   if w in self.seen: pass # HOT\n")

    def test_what_looks_like_a_search_and_is_not(self):
        self.no("def f(b):\n for w in b: pass # HOT\n",                                        # the `in` of a loop
                "def f(a, b):\n return a in b # HOT\n",                                      # once
                "def f(a, b):\n for w in g(a in b): pass # HOT\n",                           # what a loop goes over is worked out once
                "def f(a, b):\n b = set(b)\n for w in a:\n  if w in b: pass # HOT\n",
                "def f(a, b: 'x', c: dict):\n for w in a:\n  if w in c: pass # HOT\n",
                "b = {}\ndef f(a):\n for w in a:\n  if w in b: pass # HOT\n",
                "def f(a):\n for w in a:\n  if w in ('x', 'y'): pass # HOT\n",
                "def f(a, d):\n for w in a:\n  if w in d.keys(): pass # HOT\n",
                "def f(a):\n for w in a:\n  if 'x in b' == w: pass # HOT\n",
                "class A:\n def __init__(self): self.seen = set()\n def f(self, a):\n  for w in a:\n   if w in self.seen: pass # HOT\n",
                "def f(a, b):\n for w in a:\n  def g(): return 1 in b # HOT\n")               # when g runs isn't known here

    def test_text_that_grows(self):
        self.yes("copy all of s", "s = ''\nfor w in a:\n  s += w # HOT\n", "def f(a, s):\n for w in a:\n  s += f'{w},' # HOT\n", "def f(a, s):\n for w in a:\n  s += w + '\\n' # HOT\n")
        self.yes("bytearray", "s = b''\nfor w in a:\n  s += w # HOT\n")

    def test_what_looks_like_text_that_grows_and_is_not(self):
        self.no("n = 0\nfor w in a:\n  n += w # HOT\n", "def f(a, n):\n for w in a:\n  n += w # HOT\n", "s = []\nfor w in a:\n  s += 'ab' # HOT\n",
                "s = bytearray()\nfor w in a:\n  s += b'x' # HOT\n", "s = ''\ns += 'x' # HOT\n", "s = 'x'\nfor w in a:\n  s *= 2 # HOT\n")

    def test_the_front_of_a_list(self):
        self.yes("popleft", "def f(q):\n while q:\n  x = q.pop(0) # HOT\n")
        self.yes("appendleft", "q = []\nfor w in a:\n  q.insert(0, w) # HOT\n", "q = list(a)\nq = g(q)\nwhile q:\n  q.insert(0, 1) # HOT\n")
        self.yes("popleft", "q = g()\nwhile q:\n  q.pop(0) # HOT\n")

    def test_what_looks_like_the_front_of_a_list_and_is_not(self):
        self.no("import sys\nsys.path.insert(0, 'x') # HOT\n", "def f(q):\n while q:\n  q.pop() # HOT\n", "def f(q):\n while q:\n  q.pop(-1) # HOT\n", "def f(q):\n while q:\n  q.pop(0, None) # HOT\n",
                "q = {}\nwhile q:\n  q.pop(0) # HOT\n", "def f(q, i):\n while q:\n  q.insert(i, 0) # HOT\n", "def f(q):\n while q:\n  q.pop(False) # HOT\n",
                "import collections\nq = collections.deque()\nwhile q:\n  q.insert(0, 1) # HOT\n")

    def test_sorting_again(self):
        self.yes("again each time", "def f(a, xs):\n for w in a:\n  xs.append(w)\n  xs.sort() # HOT\n", "def f(a, xs):\n for w in a:\n  y = sorted(xs, key=len)[0] # HOT\n")

    def test_what_looks_like_sorting_again_and_is_not(self):
        self.no("def f(xs):\n for w in sorted(xs): pass # HOT\n", "def f(xs):\n xs.sort() # HOT\n",
                "def f(rows):\n for row in rows:\n  row.sort() # HOT\n",                        # another list each time
                "def f(a):\n for w in a:\n  xs = g(w)\n  xs.sort() # HOT\n", "def f(a, np, xs):\n for w in a:\n  np.sort(xs) # HOT\n")

    # A program, the words that must be in what is said about its line marked HOT, and the program after doing just that
    FOLLOWED = [
        ("def f(items, b):\n out = []\n for x in items:\n  if x in b: # HOT\n   out.append(x)\n return out", "make a set of it once, before the loop",
         "def f(items, b):\n out = []\n s = set(b)\n for x in items:\n  if x in s:\n   out.append(x)\n return out"),
        ("def f(items, b):\n seen = []\n for x in items:\n  if x not in seen: # HOT\n   seen.append(x)\n return seen", "keep a set beside it, made from it before the loop, and add each new item to both",
         "def f(items, b):\n seen = []\n s = set(seen)\n for x in items:\n  if x not in s:\n   seen.append(x)\n   s.add(x)\n return seen"),
        ("def f(items, b):\n seen = list(b)\n for x in items:\n  if x not in seen: # HOT\n   seen += [x]\n return seen", "keep a set beside it, made from it before the loop, and add each new item to both",
         "def f(items, b):\n seen = list(b)\n s = set(seen)\n for x in items:\n  if x not in s:\n   seen += [x]\n   s.add(x)\n return seen"),
        ("def f(items, b):\n t = 'ab'\n for x in items:\n  t += str(x) # HOT\n return t", "a list that starts with what t holds, and join them once after the loop",
         "def f(items, b):\n t = 'ab'\n p = [t]\n for x in items:\n  p.append(str(x))\n t = ''.join(p)\n return t"),
        ("def f(items, b):\n t = b'ab'\n for x in items:\n  t += str(x).encode() # HOT\n return t", "a bytearray that starts with what t holds, and turn it into bytes once after the loop",
         "def f(items, b):\n t = b'ab'\n p = bytearray(t)\n for x in items:\n  p += str(x).encode()\n t = bytes(p)\n return t"),
        ("def f(items, b):\n q = list(items)\n out = []\n while q:\n  out.append(q.pop(0)) # HOT\n  if len(out) == 5: q.append(9)\n return out, q", "deque and popleft()",
         "def f(items, b):\n from collections import deque\n q = deque(items)\n out = []\n while q:\n  out.append(q.popleft())\n  if len(out) == 5: q.append(9)\n return out, list(q)"),
        ("def f(items, b):\n q = []\n for x in items:\n  q.insert(0, x) # HOT\n return q", "deque and appendleft()",
         "def f(items, b):\n from collections import deque\n q = deque()\n for x in items:\n  q.appendleft(x)\n return list(q)"),
        ("def f(items, b):\n out = []\n for x in items:\n  out.append(sorted(b)[x % len(b)]) # HOT\n return out", "sort once before the loop and use that list",
         "def f(items, b):\n out = []\n s = sorted(b)\n for x in items:\n  out.append(s[x % len(b)])\n return out"),
        ("def f(items, b):\n h, out = [], []\n for x in items:\n  h.append(x)\n  out.append(sorted(h)[len(h) // 2]) # HOT\n return h, out", "keep a sorted copy beside it, made before the loop",
         "def f(items, b):\n import bisect\n h, out = [], []\n s = sorted(h)\n for x in items:\n  h.append(x)\n  bisect.insort(s, x)\n  out.append(s[len(h) // 2])\n return h, out"),
        ("def f(items, b):\n h, out = list(b), []\n for x in items:\n  h.append(x)\n  h.sort() # HOT\n  out.append(h[-1])\n return h, out", "sort it once before the loop, and put each new item in its place with bisect.insort",
         "def f(items, b):\n import bisect\n h, out = list(b), []\n h.sort()\n for x in items:\n  bisect.insort(h, x)\n  out.append(h[-1])\n return h, out"),
    ]

    def test_doing_what_it_says_keeps_the_result(self):
        inputs = [([], [3]), ([5, 3, 5, 1, 3, 3, 9, 1], [3, 1]), ([1, 1, 1], [2]), (list(range(20, 0, -3)) * 2, [8, 8, 2, 5])]
        for before, words, after in self.FOLLOWED:
            with self.subTest(before):
                self.yes(words, before)
                old, new = {}, {}
                exec(before, old)
                exec(after, new)
                for items, b in inputs:
                    self.assertEqual(old["f"](list(items), list(b)), new["f"](list(items), list(b)))

    def test_nothing_is_said_that_would_change_the_result(self):
        self.no("def f(a, seen):\n for w in a:\n  if w in seen: seen.remove(w) # HOT\n",               # a set forgets how often it had w
                "def f(a, g):\n for w in a:\n  b = g(w)\n  if w in b: pass # HOT\n",                  # another list each time
                "def f(a, b):\n for w in a:\n  if w in b[w]: pass # HOT\n", "def f(a, g):\n for w in a:\n  if w in g(): pass # HOT\n",
                "def f(a, b):\n for w in a:\n  b[0] = w\n  if w in b: pass # HOT\n",
                "s = ''\nfor w in a:\n  s += w # HOT\n  if len(s) > 80:\n   print(s)\n   s = ''\n",       # it is read, and begun again
                "def f(a):\n s = ''\n for w in a:\n  s += w # HOT\n  if w == 'x': return s\n",
                "def f(a, xs):\n for w in a:\n  y = sorted(xs, key=lambda p: abs(p - w))[0] # HOT\n",         # another order each time
                "def f(a, xs, d):\n for w in a:\n  d[w] = 1\n  y = sorted(xs, key=d.get) # HOT\n",
                "def f(a, d):\n for w in a:\n  d[w] += 1\n  y = sorted(d.values())[0] # HOT\n",
                "def f(a, xs):\n for w in a:\n  y = sorted(xs) # HOT\n  y.pop()\n",                          # each turn uses its copy up
                "def f(a, xs):\n for w in a:\n  for p in xs: p.v += w\n  xs.sort(key=len) # HOT\n",
                "def f(a, xs):\n for w in a:\n  xs.append(w)\n  print(xs[-1])\n  xs.sort() # HOT\n",           # it looks before it is in order
                "def f(a, xs):\n for w in a:\n  if w: xs.sort() # HOT\n",
                "def f(a, xs):\n for w in a:\n  xs.append(w)\n  xs.sort(reverse=True) # HOT\n",               # insort only goes up
                "def f(a, xs):\n for w in a:\n  xs.pop()\n  y = sorted(xs) # HOT\n")

    def test_no_guess_when_the_source_cannot_be_read(self):
        with tempfile.TemporaryDirectory() as tmp:
            bad, other = Path(tmp) / "bad.py", Path(tmp) / "a.js"
            bad.write_text("for w in a:\n  if w in b\n")
            other.write_text("x")
            for f in (bad, other, Path(tmp) / "gone.py", "<string>"):
                self.assertIsNone(less.hint(f, 2))

    def test_doing_less_comes_first_in_the_advice(self):
        with tempfile.TemporaryDirectory() as tmp:
            f = Path(tmp) / "words.py"
            f.write_text("def f(a, b):\n for w in a:\n  if w in b:\n   n = 1\n")
            for line, first in ((3, "Check what b is"), (4, "Do less of it first")):
                for item in (WORK,):
                    got = advice.advise([(8.0, "overhead", item)], {("overhead", item): Counter({(str(f), line): 8.0})}, 10.0)[0]
                    self.assertTrue(got["try"].startswith(first), got["try"])
                    self.assertIn(f"(at words.py:{line})", got["try"])
                    self.assertNotIn("NumPy", got["try"].split("Then")[0])
                    self.assertEqual(got["at_most"], .8)

    def test_one_line_under_two_causes_is_said_once(self):
        with tempfile.TemporaryDirectory() as tmp:
            f = Path(tmp) / "words.py"
            f.write_text("def f(a, b):\n for w in a:\n  if w in b:\n   n = 1\n")
            at = Counter({(str(f), 3): 1.0})
            got = advice.advise([(7.0, "overhead", WORK), (2.0, "compute", "the program's own code")], {("overhead", WORK): at, ("compute", "the program's own code"): at}, 10.0)
            self.assertEqual([a["cause"] for a in got], ["overhead"])


class Whose(unittest.TestCase):
    def test_a_line_in_a_librarys_header_is_not_the_programs(self):
        sdk = "Contents/Developer/Platforms/MacOSX.platform/Developer/SDKs/MacOSX.sdk/usr/include/c++/v1/__string/constexpr_c_functions.h"
        for f in (f"/Applications/Xcode.app/{sdk}", f"/Applications/Xcode-26.3.app/{sdk}", f"/Applications/Xcode-beta.app/{sdk}", "/Library/Developer/CommandLineTools/SDKs/MacOSX.sdk/usr/include/c++/v1/vector"):
            self.assertRegex(f, names.LIBRARY_CODE)
        for f in ("/work/x/v.cpp", "/work/x/Xcode/v.cpp", "/work/x/XcodeTools/include/v.h"):
            self.assertNotRegex(f, names.LIBRARY_CODE)


class Clocks(unittest.TestCase):
    def test_an_interruption_between_two_clock_readings(self):
        """On a busy Mac 5 ms can pass between reading one clock and the other: then no wait of a Node program found its line."""
        ticks = {"now": 0, "read": 0}

        def clock(ahead):
            def read():
                ticks["read"] += 1
                ticks["now"] += 120_000 if ticks["read"] % 7 < 3 else 1          # a tick is 125/3 ns
                return ticks["now"] + ahead
            return read
        with mock.patch.object(others.ctypes, "CDLL", lambda _: SimpleNamespace(mach_absolute_time=clock(0), mach_continuous_time=clock(24_000_000))):
            self.assertAlmostEqual(others.drift(), 1.0, delta=1e-6)


class Headline(unittest.TestCase):
    """The first sentence and the table under it are made from the same numbers, and must say the same."""
    LINE = ("/x/a.c", 3)

    def say(self, rows, unexplained=0.0, crowded=False, at=None):
        """rows: [(seconds of a run of 10, cause, item)]"""
        ranked, by = sorted(rows, reverse=True), Counter()
        for t, cause, _ in rows:
            by[cause] += t
        lines = {(c, i): Counter({self.LINE: t if at is None else at}) for t, c, i in rows}
        return advice.sentence(*advice.largest(ranked, lines, 10.0, crowded), ranked, 10.0, unexplained, by)

    def test_other_programs_had_the_cores(self):
        said = self.say([(7.2, "system", advice.NO_CORE), (2.5, "compute", "the program's own code")])
        self.assertTrue(said.startswith("For 72% of the time it was ready to run"), said)
        self.assertIn("own calculation takes 25%", said)
        self.assertNotIn("No wait", said)
        self.assertTrue(self.say([(7.2, "system", advice.NO_CORE), (2.5, "compute", "the program's own code")], crowded=True).startswith("Waiting for a free core takes 72%"))

    def test_nothing_costs_more_only_when_nothing_does(self):
        own = "the program's own code"
        self.assertIn("No wait and no overhead costs more.", self.say([(8.0, "compute", own), (1.0, "storage", "reading files")]))
        said = self.say([(4.0, "compute", own), (3.0, "storage", "reading files"), (2.9, "storage", "writing files")])       # two rows of one cause
        self.assertNotIn("No wait", said)
        self.assertIn("files and the disk together takes more, 59%", said)

    def test_the_unexplained_comes_first_when_it_is_the_largest(self):
        self.assertTrue(self.say([(2.0, "compute", "the program's own code")], 0.8).startswith("Most of the time can't be explained here (80%)"))
        self.assertTrue(self.say([(3.0, "compute", "the program's own code"), (2.9, "sync", "a lock")], 0.4).startswith("The largest part of the time can't"))

    def test_the_profilers_own_share_is_said(self):
        self.assertIn("own work was 50%", self.say([(5.0, "overhead", advice.OURS), (4.0, "compute", "the program's own code")]))

    def test_most_is_half_or_more(self):
        rows = [(8.0, "compute", "the program's own code")]
        self.assertIn(", most of it at a.c:3", self.say(rows, at=4.0))
        self.assertIn(", the largest part of it at a.c:3", self.say(rows, at=2.0))

    def test_nothing_known(self):
        self.assertIn("can't be explained", self.say([], 1.0))

    def test_a_failure(self):
        self.assertEqual(advice.failure("x", 3, "no data"), "x failed: it ended with an error, code 3. The last it said: no data.")
        self.assertEqual(advice.failure("x", 139, ""), "x failed: it ended with signal 11.")


if __name__ == "__main__":
    unittest.main()
