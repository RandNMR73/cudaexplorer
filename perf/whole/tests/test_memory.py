"""Memory by the calls that asked for it, against programs whose answers were written down before the first run: python3 perf/whole/tests/test_memory.py

Needs a Mac with an Apple chip and clang; skipped elsewhere. The Rust, Swift, Go, Node and NumPy ones are skipped where those aren't installed.
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
import attempts  # noqa: E402
import backends  # noqa: E402
import cli  # noqa: E402
import flame as F  # noqa: E402
import flames  # noqa: E402
from whole import memory as M  # noqa: E402
import record  # noqa: E402

READY = backends.load("cpu").ready().ok
MB = 1 << 20

C = r"""
#include <pthread.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mman.h>
#include <sys/wait.h>
#include <unistd.h>
#define F __attribute__((noinline))
static char *kept[400000];
volatile char sink;
F char *hold(void) { char *p = malloc(48 << 20); memset(p, 1, 48 << 20); return p; }
F void crumbs(int n) { for (int i = 0; i < n; i++) { kept[i] = malloc(1000); memset(kept[i], 1, 1000); } }
F void forget(void) { for (int i = 0; i < 3000; i++) { char *p = malloc(4096); memset(p, 1, 4096); kept[i] = p; } }
F void tidy(void) { static char *k[3000]; for (int i = 0; i < 3000; i++) { k[i] = malloc(4096); memset(k[i], 1, 4096); } usleep(20000); for (int i = 0; i < 3000; i++) free(k[i]); }
F void work(void) { for (int i = 0; i < 400000; i++) { char *p = malloc(5000); p[i % 5000] = 1; sink = p[i % 5000]; free(p); } }
F char *spread(void) { char *p = mmap(0, 256 << 20, PROT_READ | PROT_WRITE, MAP_ANON | MAP_PRIVATE, -1, 0); memset(p, 1, 32 << 20); return p; }
F char *unused(void) { return malloc(64 << 20); }
F void *twenty(void *x) { char *p = malloc(20 << 20); memset(p, 1, 20 << 20); usleep(80000); free(p); return x; }
F void *ten(void *x) { char *p = malloc(10 << 20); memset(p, 1, 10 << 20); usleep(80000); free(p); return x; }
F void make(void) { for (int i = 0; i < 8000; i++) { kept[i] = malloc(4000); memset(kept[i], 1, 4000); } }
F void *eat(void *x) { usleep(20000); for (int i = 0; i < 8000; i++) free(kept[i]); return x; }
F char *grow(void) { char *p = 0; for (size_t n = 1 << 20; n <= 32 << 20; n *= 2) { p = realloc(p, n); memset(p, 1, n); } return p; }
F char *child(void) { char *p = malloc(8 << 20); memset(p, 1, 8 << 20); return p; }
F char *parent(void) { char *p = malloc(24 << 20); memset(p, 1, 24 << 20); return p; }
int main(int c, char **v) {
    char w = v[1][0]; pthread_t a, b;
    if (w == 'p') { char *p = hold(); crumbs(10000); usleep(20000); free(p); usleep(20000); }
    if (w == 'l') { forget(); tidy(); }
    if (w == 'c') work();
    if (w == 'm') { sink = *spread(); usleep(20000); }
    if (w == 'u') { sink = *unused(); usleep(20000); }
    if (w == 't') { pthread_create(&a, 0, twenty, 0); pthread_create(&b, 0, ten, 0); pthread_join(a, 0); pthread_join(b, 0); }
    if (w == 'x') { make(); pthread_create(&a, 0, eat, 0); pthread_join(a, 0); usleep(20000); }
    if (w == 'g') { sink = *grow(); usleep(20000); }
    if (w == 'f') { sink = *parent(); pid_t k = fork(); if (!k) { sink = *child(); usleep(60000); exit(0); } int s; waitpid(k, &s, 0); }
    return 0;
}
"""
# the answers, for each program: (width, function, bytes expected), then what the width's total must not pass
ANSWERS = {
    "peak": [("peak", "hold", 48 * MB), ("peak", "crumbs", 10000 * 1000), ("end", "hold", 0), ("end", "crumbs", 10000 * 1000)],
    "leak": [("end", "forget", 3000 * 4096), ("end", "tidy", 0), ("peak", "tidy", 3000 * 4096), ("bytes", "tidy", 3000 * 4096)],
    "churn": [("bytes", "work", 400000 * 5000), ("count", "work", 400000), ("peak", "work", 0)],
    "map": [("peak", "spread", 32 * MB), ("bytes", "spread", 0)],
    "threads": [("peak", "twenty", 20 * MB), ("peak", "ten", 10 * MB), ("end", "twenty", 0)],
    "xthread": [("peak", "make", 8000 * 4000), ("end", "make", 0)],
    "grow": [("peak", "grow", 32 * MB), ("end", "grow", 32 * MB)],
    "fork": [("peak", "parent", 24 * MB), ("peak", "child", 8 * MB), ("end", "parent", 24 * MB)],
}
PYTHON = """
import array, time
def numbers(n):
    return [float(i) for i in range(n)]
def plain(n):
    return array.array('d', [0.5]) * n
a = numbers(1000000)
b = plain(1000000)
time.sleep(0.03)
"""
NUMPY = """
import numpy, time
def boxed(n):
    return list(map(float, range(n)))
def packed(n):
    return numpy.ones(n)
a = boxed(500000)
b = packed(4000000)
time.sleep(0.03)
"""
CPP = """
#include <vector>
#include <unistd.h>
__attribute__((noinline)) std::vector<double> *fill() { auto *v = new std::vector<double>(2000000, 1.0); return v; }
int main() { auto *v = fill(); usleep(20000); return (*v)[5] != 1.0; }
"""
RUST = """
#[inline(never)] fn fill() -> Vec<u64> { vec![7u64; 2_000_000] }
#[inline(never)] fn boxes() -> Vec<Box<[u8; 1000]>> { (0..10_000).map(|_| Box::new([1u8; 1000])).collect() }
fn main() { let a = fill(); let b = boxes(); std::thread::sleep(std::time::Duration::from_millis(20)); println!("{}", a[9] as usize + b.len()); }
"""
SWIFT = """
import Foundation
final class Node { var a = (1, 2, 3, 4); var next: Node?; init(_ n: Node?) { next = n } }
@inline(never) func chain() -> Node? { var n: Node? = nil; for _ in 0..<100_000 { n = Node(n) }; return n }
@inline(never) func fill() -> [Double] { return [Double](repeating: 1, count: 2_000_000) }
let a = fill(); let b = chain(); usleep(20000); print(a[3], b!.a.0); exit(0)
"""
GO = """
package main
import ("fmt"; "time")
var keep [][]byte
//go:noinline
func hold() { for i := 0; i < 3000; i++ { b := make([]byte, 10240); b[0] = 1; keep = append(keep, b) } }
func main() { hold(); time.Sleep(20 * time.Millisecond); fmt.Println(len(keep)) }
"""
NODE = """
const keep = [];
function hold() { for (let i = 0; i < 200000; i++) keep.push({ a: i, b: [i, i + 1, i + 2] }); }
hold();
setTimeout(() => {}, 60);
setTimeout(() => console.log(keep.length), 120);
"""


def held(f, width, function) -> tuple:
    """(amount, error) under one function."""
    rows = [(v, e) for s, v, e in F.width(f, width)["values"] if any(x["name"].split("(")[0].split("::")[-1].split(".")[-1] == function for x in F.path(f, s))]
    return sum(v for v, _ in rows), F.error(e for _, e in rows)


class Advice(unittest.TestCase):
    """What is said of a saved answer's memory. No Mac needed."""

    def kept(self, peak):
        m = F.Maker()
        a, b = [("load", "/x/a.c", 3, "own")], [("save", "/x/a.c", 7, "own")]
        m.width("peak", "Held at the peak", "B", "sampled", {m.stack(a): (0.8 * peak, 0.0), m.stack(b): (0.05 * peak, 0.0)})
        m.width("bytes", "Allocated", "B", "sampled", {m.stack(a): (peak, 0.0)})
        m.width("count", "Number", "allocations", "sampled", {m.stack(a): (peak / 24, 0.0)})
        k = {"id": "x-1", "when": 1, "request": {"command": ["a"]}, "record": {"backend": "cpu", "memory": {"unit": "B", "source": "sampled", "physical": 1 << 34, "allocated": peak, "allocations": 9, "notes": [], "peak": {
            "footprint": peak, "program": peak, "at": 1.0, "error": 0, "parts": [{"name": "asked for by calls that are known", "bytes": 0.85 * peak, "source": "sampled"}, {"name": "unexplained", "bytes": 0.15 * peak, "source": "measured"}]}}}}
        cli.write_new(cli.flame_file("x-1"), m.done())
        return k

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        os.environ["KERNEL_EXPLORER_HOME"] = self.tmp.name

    def tearDown(self):
        del os.environ["KERNEL_EXPLORER_HOME"]
        self.tmp.cleanup()

    def test_which_copy_of_a_javascript_heap_tells_of_the_peak(self):
        copy = lambda t, size: (t, [(("f",), size, 0.0)])  # noqa: E731
        early, late, small = copy(1.0, 1 * MB), copy(3.0, 25 * MB), copy(3.0, 2 * MB)
        pick = lambda copies, t, room: (lambda c: (c[0], c[2]))(M.copy_near(copies, t, room))  # noqa: E731
        self.assertEqual(pick([early, late], 1.1, 40 * MB), (3.0, True))             # the nearest one is from before it was filled
        self.assertEqual(pick([copy(1.0, 25 * MB), small], 2.9, 40 * MB), (1.0, True))  # and here the later one from after it was let go
        self.assertEqual(pick([early, late], 1.1, 10 * MB), (1.0, True))             # more than the engine had can't have been there
        self.assertEqual(pick([copy(1.0, 25 * MB), late], 2.0, 40 * MB)[1], False)
        self.assertEqual(pick([early, late], 4.0, 40 * MB), (3.0, False))            # after the last copy there is only one side
        self.assertEqual(pick([late], 1.0, 40 * MB), (3.0, False))

    def test_a_copy_that_may_not_fit_the_peak_is_said(self):
        class P:
            program, how, goheap, jsheap = "/x/node", 0, {}, [1]
        class Names:
            go = False
        told = {}
        for unsure in (True, False):
            p = P()
            p.jslook = {101.5: (103.0, unsure)}
            peak = {"footprint": 9e6, "program": 9e6, "at": 1.5, "parts": [{"name": "unexplained", "bytes": 0}]}
            told[unsure] = [n for n in M.notes({"peak": peak}, [p], {}, {p: Names}, 0, 100.0) if "from a copy" in n]
        self.assertEqual(told[False], [])
        self.assertEqual(len(told[True]), 1)
        self.assertIn("1.50 s after it", told[True][0])

    def test_memory_is_a_problem_only_when_there_is_little_left(self):
        small, large = flames.memory(self.kept(100 * MB)), flames.memory(self.kept(12 << 30))
        self.assertEqual((small["problem"], large["problem"]), (False, True))
        self.assertIn("isn't what slows it down", small["why"])
        self.assertEqual([(a["file"], a["line"]) for a in large["advice"]], [("/x/a.c", 3)])            # 5% isn't worth a word
        self.assertIn("many small objects, 24 bytes each", large["advice"][0]["try"])
        self.assertAlmostEqual(large["advice"][0]["at_most"], 0.8 * (12 << 30), delta=1e7)

    def test_a_goal_about_memory(self):
        run = lambda m: {"memory": m, "seconds": 1.0}  # noqa: E731
        old, new = attempts.metric_of([run(100 * MB + i) for i in range(5)], "memory"), attempts.metric_of([run(50 * MB + i) for i in range(5)], "memory")
        self.assertEqual([attempts.judge(old, new, True)[0], attempts.judge(new, old, True)[0], attempts.judge(old, old, True)[0]], ["smaller", "larger", "unclear"])
        self.assertIsNone(attempts.metric_of([run(None)], "memory"))
        self.assertEqual(attempts.metric_of([run(None)])["unit"], "s")
        self.assertIn("0.5x the memory", attempts.traded([new, old])[0])
        steps = flames.steps(self.kept(100 * MB), (), old)
        self.assertEqual((steps[0]["where"][0]["line"], round(steps[0]["at_most"]["saves"], 2)), (3, 0.8))

    @unittest.skipUnless(sys.platform == "darwin", "macOS's own count")
    def test_the_kernels_count(self):
        p = subprocess.Popen([sys.executable, "-c", "x = b'1' * 60_000_000"])
        got = flames.peak_of(p.pid)
        self.assertEqual(p.wait(), 0)
        self.assertGreater(got, 60_000_000)
        self.assertLess(got, 110_000_000)


@unittest.skipUnless(READY, "needs a Mac with an Apple chip and clang")
class Memory(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.dir = Path(cls.tmp.name)
        cls.exe = cls.make("mem.c", C, "/usr/bin/clang", "-g", "-O1", "-fno-builtin", "-fno-optimize-sibling-calls")        # or the compiler leaves out malloc and free, and jumps to the last call

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    @classmethod
    def make(cls, name, text, *compiler):
        (cls.dir / name).write_text(text)
        out = cls.dir / name.replace(".", "_")
        subprocess.run([*compiler, str(cls.dir / name), "-o", str(out)], check=True, capture_output=True)
        return out

    def why(self, *command):
        rec = backends.why(backends.Request(path=None, command=tuple(map(str, command)), options={"once": True}), "cpu")
        f = rec.pop("flame")
        self.assertEqual(record.problems(rec) + F.problems(f), [])
        return rec, f

    def near(self, f, width, function, want, slack=0.03):
        got, error = held(f, width, function)
        # three times the usual error: with some fifty numbers, one outside twice the error is expected
        self.assertLessEqual(abs(got - want), 1.6 * error + slack * want + (300 if width == "count" else 0.4 * MB), f"{width} {function}: {got:,.0f} +- {error:,.0f}, and it is {want:,.0f}")
        return got

    def test_planted(self):
        for name, rows in ANSWERS.items():
            with self.subTest(name):
                rec, f = self.why(self.exe, name)
                for width, function, want in rows:
                    self.near(f, width, function, want)
                m = rec["memory"]
                for part in (m["peak"], m["end"]):
                    self.assertLess(abs(part["parts"][-1]["bytes"]), max(1.5 * MB, 0.1 * part["footprint"]), (name, part["parts"]))
                if name == "churn":
                    self.assertLess(m["peak"]["program"], 12 * MB)
                    self.assertGreaterEqual(m["allocations"], 400000)
                    self.assertLess(m["allocations"], 402000)

    def test_memory_never_touched_is_not_in_the_footprint(self):
        rec, f = self.why(self.exe, "untouched")
        self.near(f, "peak", "unused", 64 * MB)
        self.assertLess(rec["memory"]["peak"]["footprint"], 12 * MB)
        self.assertLess(next(p["bytes"] for p in rec["memory"]["peak"]["parts"] if p["name"] == "asked for and never touched"), -60 * MB)
        self.assertIn("never touched", F.width(f, "peak")["said"])

    def test_the_peak_agrees_with_the_kernel_without_us(self):
        """/usr/bin/time -l runs the program alone and prints the kernel's own peak."""
        for name in ("peak", "map", "xthread"):         # not grow: realloc moves the block in some runs and not in others, with or without us
            said = subprocess.run(["/usr/bin/time", "-l", str(self.exe), name], capture_output=True, text=True).stderr
            alone = next(int(l.split()[0]) for l in said.splitlines() if "peak memory footprint" in l)
            rec, _ = self.why(self.exe, name)
            self.assertLess(abs(rec["memory"]["peak"]["program"] - alone), 0.05 * alone + 2.5 * MB, (name, rec["memory"]["peak"], alone))

    def test_python(self):
        (self.dir / "p.py").write_text(PYTHON)
        for python in filter(None, (shutil.which(x) for x in ("python3.11", "python3.13", "python3.14", "python3.15"))):
            with self.subTest(python):
                _, f = self.why(python, self.dir / "p.py")
                self.near(f, "peak", "numbers", 1000000 * 24 + 8448728, 0.05)       # a float is 24 bytes; the list grew to 8.4 MB
                got = self.near(f, "peak", "plain", 8000000, 0.05)
                self.assertGreater(got, 7e6)
                self.assertTrue(any(x["line"] == 4 and x["file"].endswith("p.py") for s, _, _ in F.width(f, "peak")["values"] for x in F.path(f, s)))

    def test_numpy(self):
        python = next((x for x in map(shutil.which, ("python3.15", "python3.14")) if x and subprocess.run([x, "-c", "import numpy"], capture_output=True).returncode == 0), None)
        if not python:
            self.skipTest("no NumPy")
        (self.dir / "n.py").write_text(NUMPY)
        _, f = self.why(python, self.dir / "n.py")
        self.near(f, "peak", "packed", 32000000)
        self.near(f, "peak", "boxed", 500000 * 24 + 4 * MB, 0.08)

    def test_other_languages(self):
        for name, text, compiler, answers in (
                ("v.cpp", CPP, ["/usr/bin/clang++", "-g", "-O1", "-std=c++17"], [("peak", "fill", 16000000)]),
                ("r.rs", RUST, ["rustc", "-g", "-O"], [("peak", "fill", 16000000), ("peak", "boxes", 10000 * 1000 + 80000)]),
                ("s.swift", SWIFT, ["swiftc", "-g", "-O"], [("peak", "fill", 16000032), ("peak", "chain", 100000 * 64)]),
                ("g.go", GO, ["go", "build"], [("peak", "hold", 3000 * 10240)]),
        ):
            if not shutil.which(compiler[0]):
                continue
            with self.subTest(name):
                if name == "g.go":
                    (self.dir / name).write_text(text)
                    exe = self.dir / "go_exe"
                    subprocess.run(["go", "build", "-o", str(exe), str(self.dir / name)], check=True, capture_output=True, env=dict(os.environ, GO111MODULE="off"))
                else:
                    exe = self.make(name, text, *compiler)
                _, f = self.why(exe)
                for row in answers:
                    self.near(f, *row)

    def test_node(self):
        if not shutil.which("node"):
            self.skipTest("no Node")
        (self.dir / "n.js").write_text(NODE)
        rec, f = self.why("node", self.dir / "n.js")
        got, _ = held(f, "peak", "hold")
        want = 200000 * (32 + 16 + 40) + 1.6 * MB               # an object with two fields and its elements' header, its array and the array's elements; V8's own layouts, so a wide range
        self.assertTrue(0.6 * want < got < 1.6 * want, (got, want))
        self.assertTrue(any("V8" in n for n in rec["memory"]["notes"]))

    def test_stopped_and_switched_off(self):
        os.environ["PERF_WHOLE_MEMORY"] = "0"
        try:
            rec, f = self.why(self.exe, "peak")
        finally:
            del os.environ["PERF_WHOLE_MEMORY"]
        self.assertNotIn("memory", rec)
        self.assertEqual([w["id"] for w in f["widths"]], ["time", "busy"])


class Flames(unittest.TestCase):
    """The format and what is read from it. No Mac needed."""

    def two(self):
        out = []
        for big in (10 * MB, 2 * MB):
            m = F.Maker()
            a, b = [("main", "/x/a.c", 9, "own"), ("load", "/x/a.c", 3 if big > 5 * MB else 5, "own"), ("malloc", "", 0, "system")], [("main", "/x/a.c", 9, "own"), ("save", "/x/a.c", 7, "own")]
            m.width("peak", "Held at the peak", "B", "sampled", {m.stack(a): (big, 1e9), m.stack(b): (MB, 0.0)})
            m.width("energy", "Energy", "J", "modelled", {m.stack(b): (0.5, 0.0)})
            out.append(m.done())
        return out

    def test_format(self):
        f = json.loads(json.dumps(self.two()[0]))
        self.assertEqual(F.problems(f), [])
        self.assertEqual(F.width(f, "peak")["total"], 11 * MB)
        for spoil in (lambda g: g["stacks"].append([99]), lambda g: g["widths"][0]["values"].append([0, -1, 0]), lambda g: g["widths"].append(g["widths"][0]), lambda g: g["frames"].append(["x", "", 0, "?"])):
            g = json.loads(json.dumps(f))
            spoil(g)
            self.assertTrue(F.problems(g))

    def test_biggest(self):
        f = self.two()[0]
        v = F.width(f, "peak")["values"]
        self.assertEqual([r["path"] for r in F.biggest(f, v)], [["main (a.c:9)", "load (a.c:3)", "malloc"], ["main (a.c:9)", "save (a.c:7)"]])
        self.assertEqual([(r["name"], r["line"], r["amount"]) for r in F.biggest(f, v, "line")], [("load", 3, 10 * MB), ("save", 7, MB)])
        self.assertEqual({r["name"]: r["amount"] for r in F.biggest(f, v, "function")}["main"], 11 * MB)
        self.assertEqual(len(F.biggest(f, v, find="save")), 1)

    def test_difference(self):
        a, b = self.two()
        d = F.difference(a, b, "peak")
        self.assertEqual((d["before"], d["after"]), (11 * MB, 3 * MB))
        rows = F.moved(d)
        self.assertEqual([(r["path"][1], r["before"], r["after"], r["sure"]) for r in rows], [("load (a.c:5)", 10 * MB, 2 * MB, True)])     # the line moved, the path is the same

    def test_folding_charges_the_caller_and_loses_nothing(self):
        m = F.Maker()
        main, mine, lib, sys_ = ("main", "/x/a.py", 9, "own"), ("json_mine", "/x/json_mine.py", 3, "own"), ("dumps", "/lib/json/encoder.py", 5, "library"), ("write", "", 0, "system")
        m.width("time", "Time", "s", "sampled", {m.stack([main]): (1.0, 0.0), m.stack([main, lib]): (2.0, 1.0), m.stack([main, lib, mine]): (4.0, 0.0), m.stack([main, mine, sys_]): (8.0, 0.0), m.stack([lib]): (16.0, 0.0)}, total=40.0)
        f = m.done()
        before = json.dumps(f)

        def paths(g):
            return {tuple(x["name"] for x in F.path(g, s)): v for s, v, _ in F.width(g, "time")["values"]}
        want = {("main",): 3.0, ("main", "json_mine"): 4.0, ("main", "json_mine", "write"): 8.0, (F.NOBODY[0],): 16.0}
        for fold in (["library"], ["JSON/enc"], ["json"]):                                          # never the person's own json_mine
            g = F.reshaped(f, fold)
            self.assertEqual(F.problems(g), [])
            self.assertEqual((paths(g), F.width(g, "time")["total"]), (want, 40.0))
        self.assertAlmostEqual(next(e for s, v, e in F.width(g, "time")["values"] if v == 3.0), 1.96, 2)
        g = F.reshaped(f, hide=["json_mine"])
        self.assertEqual((paths(g), F.width(g, "time")["total"], F.width(g, "time")["hidden"]), ({("main",): 1.0, ("main", "dumps"): 2.0, ("dumps",): 16.0}, 28.0, 12.0))
        self.assertEqual(json.dumps(f), before)
        for bad in ({"fold": ["json_mine"]}, {"hide": ["json"]}):
            with self.assertRaises(KeyError):
                F.reshaped(f, **bad)

    def test_many_stacks_are_added_up(self):
        m = F.Maker()
        m.width("time", "Time", "s", "sampled", {m.stack([("f%d" % i, "", 0, "own")]): (1.0, 0.0) for i in range(F.MOST + 500)})
        f = m.done()
        self.assertEqual(F.problems(f), [])
        self.assertAlmostEqual(sum(v for _, v, _ in F.width(f, "time")["values"]), F.MOST + 500)
        self.assertLessEqual(len(F.width(f, "time")["values"]), F.MOST + 1)


if __name__ == "__main__":
    unittest.main()
