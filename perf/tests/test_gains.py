"""Experiments: what goes into the library and comes out, the arithmetic, the laws, and the words. Nothing here depends on time or on how busy the Mac is:
where a program runs, only counts and shares that the library takes inside one run are looked at. perf/whole/check_gains.py compares gains with real fixes."""
import contextlib
import io
import json
import math
import os
import random
import shutil
import struct
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

PERF = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PERF))
import attempts  # noqa: E402
import cli  # noqa: E402
import gains  # noqa: E402
from whole import causal, scaling  # noqa: E402

PLANTED = PERF / "whole/planted_gains"
MAC = sys.platform == "darwin" and shutil.which("clang")


def line_of(file, mark):
    return next(i for i, x in enumerate((PLANTED / file).read_text().splitlines(), 1) if x.rstrip().endswith(f"// LINE {mark}"))


def row(line, share, curve, file="/w/a.c"):
    """A tried line. `curve` is {per cent faster: (gain, low, high)}."""
    return {"file": file, "line": line, "function": f"f{line}", "time": share, "curve": [{"faster": s, "gain": {"value": v, "low": a, "high": b, "samples": 5}} for s, (v, a, b) in curve.items()]}


class Arithmetic(unittest.TestCase):
    def test_a_range_is_students(self):
        x = causal.spread([1.0, 2.0, 3.0])
        self.assertAlmostEqual(x["value"], 2.0)
        self.assertAlmostEqual(x["high"] - 2.0, 2.920 / math.sqrt(3))
        self.assertIsNone(causal.spread([1.0])["low"])

    def test_a_disturbed_run_is_made_again_and_its_time_isnt_looked_at(self):
        def c(ready, seconds):
            return {"runnable": ready, "cpu_user": 90, "cpu_system": 10, "p_user": 90, "p_system": 10, "seconds": seconds}
        some = iter([c(50, 1), c(0, 9), c(20, 2), c(2, 5)])
        best = []
        got, _, n = causal.calm(lambda: (next(some), None), best)
        self.assertEqual((got["seconds"], n, best), (9, 3, [0.0]))        # the calmest, though it took longest
        self.assertEqual(causal.calm(lambda: (next(some), None), best)[2], 1)
        self.assertAlmostEqual(causal.disturbed({**c(0, 1), "p_user": 40}), 0.5)

    def test_latency_is_littles_law(self):
        # 2 inside on average for 1000 ticks, 10 came: 2 * 1000 / 10 = 200 ticks each
        e = [{"ticks": 1000, "visits": 10, "inside": 2000}]
        self.assertAlmostEqual(causal.cost_of("latency", e), 200 * causal.R.TICK)
        self.assertAlmostEqual(causal.cost_of("rate", e), 100 * causal.R.TICK)
        self.assertIsNone(causal.cost_of("rate", [{"ticks": 1000, "visits": 0, "inside": 0}]))

    def test_a_rate_from_many_short_experiments(self):
        dice, some = random.Random(1), []
        for i in range(300):
            line, faster = ((0, 0), (1, 50), (2, 50))[i % 3]
            each = 1000 * (0.7 if line == 1 else 1.0) * dice.uniform(0.95, 1.05)
            some.append({"line": line, "faster": faster, "ticks": each * 20, "visits": 20, "inside": 0})
        rows, base = causal.inside_runs(some, "rate", [{"key": "a"}, {"key": "b"}], {"a": 1, "b": 2}, [50])
        a, b = (r["curve"][0]["gain"] for r in rows)
        self.assertTrue(a["low"] < 0.3 < a["high"] and a["high"] - a["low"] < 0.03, a)
        self.assertTrue(b["low"] < 0 < b["high"], b)
        self.assertEqual(base["samples"], 100)

    def test_the_order_is_by_gain_and_says_where_time_misleads(self):
        rows = causal.judge([row(1, 0.5, {25: (0.0, -0.01, 0.01), 50: (0.0, -0.01, 0.01)}), row(2, 0.3, {25: (0.13, 0.12, 0.14), 50: (0.23, 0.22, 0.24)}), row(3, 0.2, {50: (0.1, 0.08, 0.12)}), row(4, 0.1, {50: (-0.05, -0.07, -0.03)})])
        self.assertEqual([(r["line"], r["rank"], r["time_rank"], r["verdict"], r["agrees"]) for r in rows], [(2, 1, 2, "gains", False), (3, 2, 3, "gains", True), (1, 3, 1, "nothing", False), (4, 4, 4, "slower", False)])
        said = causal.sentence(rows, {"kind": "total", "name": None})
        self.assertIn("a.c:2 (f2) 50% faster would shorten the whole run by 23%", said)
        self.assertIn("Most time goes to a.c:1 (f1), 50% of it, but making that faster gains nothing", said)

    def test_noise_is_no_gain(self):
        rows = causal.judge([row(1, 1.0, {50: (0.2, -0.3, 0.7)})])
        self.assertEqual(rows[0]["verdict"], "nothing")
        self.assertIn("No line that was tried", causal.sentence(rows, {"kind": "total", "name": None}))
        self.assertIn("Too few", causal.sentence(causal.judge([row(1, 1.0, {50: (0.2, None, None)})]), {"kind": "total", "name": None}))

    def test_the_marks_a_goal_can_use(self):
        points = {0: (causal.EVENT, "done"), 1: (causal.BEGIN, "frame"), 2: (causal.FINISH, "frame"), 3: (causal.BEGIN, "open")}
        self.assertEqual(causal.goal_of(points, "latency", ""), {"kind": "latency", "name": "frame", "at": 1, "end": 2})
        self.assertEqual(causal.goal_of(points, "rate", "frame")["at"], 2)
        for bad in (lambda: causal.goal_of(points, "rate", ""), lambda: causal.goal_of(points, "latency", "open"), lambda: causal.goal_of({}, "rate", "")):
            with self.assertRaises(causal.Failed):
                bad()


class Laws(unittest.TestCase):
    SIZES = [1000, 2000, 4000, 8000, 16000]

    def test_powers(self):
        for power, fixed in ((1, 5.0), (2, 0.0), (2, 3.0), (1.5, 1.0)):
            f = scaling.fit_power(self.SIZES, [fixed + (n / 1000) ** power for n in self.SIZES])
            self.assertAlmostEqual(f["power"], power, 1)
            self.assertAlmostEqual(scaling.at(f, 32000), fixed + 32 ** power, delta=0.02 * 32 ** power)
        self.assertEqual(scaling.fit_power(self.SIZES, [2.0] * 5)["power"], 0)
        self.assertIsNone(scaling.fit_power(self.SIZES[:3], [1, 2, 3]))
        self.assertIsNone(scaling.fit_power([1000, 1100, 1200, 1300], [1, 2, 3, 4]))      # too narrow to tell

    def test_a_cost_from_few_samples_counts_for_less(self):
        dice, off = random.Random(5), 0
        for _ in range(30):
            true = [2 * (n / 1000) ** 2 for n in self.SIZES]                  # samples: 2 at the smallest size, 512 at the largest
            looks = [max(0, round(dice.gauss(t, math.sqrt(t)))) for t in true]
            costs = [k if k >= scaling.FEW else 0.0 for k in looks]
            f = scaling.fit_power(self.SIZES, costs, [math.sqrt(1 / max(1, k) + 0.03 ** 2) for k in looks])
            off += f is not None and not f["low"] <= 2 <= f["high"]
        self.assertLessEqual(off, 7)            # about 3 of 30 are to be expected from a 90% range

    def test_noise_widens_the_range_and_words_say_so(self):
        dice = random.Random(3)
        noisy = scaling.fit_power(self.SIZES, [(n / 1000) ** 2 * dice.uniform(0.9, 1.1) for n in self.SIZES])
        self.assertTrue(noisy["low"] <= 2 <= noisy["high"] and noisy["high"] - noisy["low"] > 0.05, noisy)
        self.assertEqual(scaling.words_of({"power": 2, "low": 1.9, "high": 2.1}), "like n squared")
        self.assertIn("n log n", scaling.words_of({"power": 1.1, "low": 1.0, "high": 1.2}))
        self.assertIn("somewhere", scaling.words_of({"power": 2, "low": 1, "high": 3}))

    def test_the_scalability_law(self):
        f = scaling.fit_usl([1, 2, 3, 4], [(1 + 0.1 * (n - 1) + 0.02 * n * (n - 1)) / n for n in (1, 2, 3, 4)])
        self.assertAlmostEqual(f["serial"], 0.1)
        self.assertAlmostEqual(f["crosstalk"], 0.02)
        self.assertAlmostEqual(f["best_n"], math.sqrt(0.9 / 0.02))
        self.assertIsNone(scaling.fit_usl([1, 2, 4], [1, 0.5, 0.25]))
        self.assertIsNone(scaling.fit_usl([2, 3, 4, 5], [1, 1, 1, 1]))

    def test_a_bend(self):
        ns = [2 ** k for k in range(8)]
        b = scaling.bend(ns, [1, 1, 1, 1, 1.5, 2.25, 3.4, 5.1])
        self.assertTrue(b["after"] <= 8 <= b["before"] and abs(b["slope"]) < 0.05 and b["then"] > 0.5, b)
        self.assertIsNone(scaling.bend(ns, [n ** 0.5 for n in ns]))
        self.assertIsNone(scaling.bend(ns[:5], [1, 1, 1, 2, 4]))

    def test_a_cache_is_named_only_when_its_size_lies_there(self):
        has = {"l1": 128 << 10, "l2": 16 << 20}

        def points(cycles):
            return [{"n": n, "counts": {"instructions": 1e9, "cycles": c, "seconds": c / 4e9, "cpu": c / 4e9, "kernel": 0.0, "bytes": 1 << 20}} for n, c in cycles.items()]
        some = points({16384: 1e9, 65536: 1e9, 262144: 3e9, 1048576: 3e9})
        got = scaling.why_bent("setting", some, {"after": 65536, "before": 262144, "slope": 0, "then": 1}, has, 1)
        self.assertEqual((got["id"], got["limit"]["name"]), ("memory", "the first cache"))
        self.assertIsNone(scaling.why_bent("setting", some, {"after": 65536, "before": 262144, "slope": 0, "then": 1}, has, 0)["limit"])

    def test_values(self):
        self.assertEqual(scaling.values_of("1..8"), [1, 2, 4, 8])
        self.assertEqual(scaling.values_of("1..6"), [1, 2, 4, 6])
        self.assertEqual(scaling.values_of("100..200:50"), [100, 150, 200])
        self.assertEqual(scaling.values_of("64K,1M"), [65536, 1 << 20])
        for bad in ("", "5", "8..1", "a..b", "1..1000000:1", "0..4", "1,,2"):
            with self.assertRaises(causal.Failed, msg=bad):
                scaling.values_of(bad)
        self.assertEqual(scaling.filled(["./p", "-t{n}"], {"A": "{size}"}, "size", 4), (["./p", "-t4"], {"A": "4"}))
        with self.assertRaises(causal.Failed):
            scaling.filled(["./p"], {}, "n", 4)

    def test_a_log_can_be_named(self):
        """What the shared code that names addresses asks of a process, a log of ours has too."""
        log = mock.Mock(images=[], events=[(causal.SAMPLE, 1, 24000, (0x1000, 0x2000))])
        code = causal.Code(log)
        self.assertEqual(code.time[None], 24000)

    def test_lost_time_adds_up(self):
        one = {"seconds": 4.0, "cpu": 4.0, "fast": 4.0, "instructions": 4e9, "fast_instructions": 4e9, "ready": 0.0}
        four = {"seconds": 2.0, "cpu": 5.0, "fast": 5.0, "instructions": 4.4e9, "fast_instructions": 4.4e9, "ready": 0.2}
        seen = {"elapsed": 2.0, "running": {4: 0.9, 3: 0.4, 1: 0.7}, "waits": {causal.LOCK: 0.4}}
        rows = scaling.lost(4, one, four, seen, 0.001)
        self.assertAlmostEqual(sum(r["share"] for r in rows), 1.0)
        got = {r["id"]: r["share"] for r in rows}
        self.assertAlmostEqual(got["useful"], 0.5)
        self.assertAlmostEqual(got["lock"], 0.05)
        self.assertAlmostEqual(got["serial"], (3 * 0.7 - 0.003) / 8, 3)
        self.assertAlmostEqual(got["extra_work"], 0.4 / 8)
        self.assertAlmostEqual(got["slower_work"], 0.6 / 8)
        self.assertEqual(rows[-1]["id"], "unexplained")


class Next(unittest.TestCase):
    """`next` with an experiment on the same program."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp)
        p = mock.patch.dict(os.environ, KERNEL_EXPLORER_HOME=self.tmp)
        p.start()
        self.addCleanup(p.stop)

    def kept(self):
        rows = [{"id": "a", "share": 0.5, "at_most": {"saves": 0.5}, "where": [{"file": "/w/a.c", "line": 1, "share": 0.5}]}, {"id": "b", "share": 0.3, "at_most": {"saves": 0.3}, "where": [{"file": "/w/a.c", "line": 2, "share": 0.3}]},
                {"id": "c", "share": 0.1, "at_most": {"saves": 0.1}, "where": []}]
        return {"request": {"command": ["./p"], "folder": "/w"}, "file_sha256": "x"}, rows

    def experiment(self, reliable=True, sha="x"):
        rows = causal.judge([row(1, 0.5, {50: (0.0, -0.01, 0.01)}), row(2, 0.3, {50: (0.23, 0.22, 0.24)})])
        return gains.save("causal", ["./p"], "/w", sha, {"goal": {"kind": "total", "name": None}, "rows": rows, "answer": "A", "reliable": reliable})

    def test_it_decides_the_order(self):
        kept, rows = self.kept()
        self.assertIsNone(gains.about(kept))
        self.assertEqual([r["id"] for r in attempts.by_experiment(rows, None)], ["a", "b", "c"])
        x = self.experiment()
        self.assertEqual(gains.about(kept)["id"], x["id"])
        got = attempts.by_experiment(rows, gains.about(kept))
        self.assertEqual([r["id"] for r in got], ["b", "c", "a"])
        self.assertEqual((got[0]["experiment"]["value"], got[0]["experiment"]["source"], got[1]["experiment"]), (0.23, "experiment", None))
        self.assertIn("shortens the whole run by 23% (22% to 24%)", gains.said(got[0]["experiment"]))
        self.assertIn("gains nothing", gains.said(got[2]["experiment"]))

    def test_a_busy_one_doesnt_and_another_program_isnt_used(self):
        kept, rows = self.kept()
        self.experiment(reliable=False)
        got = attempts.by_experiment(rows, gains.about(kept))
        self.assertEqual([r["id"] for r in got], ["a", "b", "c"])
        self.assertIn("busy", gains.said(got[1]["experiment"]))
        self.assertIsNone(gains.about({**kept, "file_sha256": "changed"}))
        self.assertIsNone(gains.about({"request": {"file": "/w/a.c"}, "file_sha256": "x"}))


@unittest.skipUnless(MAC, "needs a Mac with clang")
class Command(unittest.TestCase):
    def ask(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = gains.main(list(argv))
        return code, out.getvalue(), err.getvalue()

    def test_nothing_runs_without_leave(self):
        with mock.patch.object(causal, "experiment", side_effect=AssertionError), mock.patch.object(scaling, "sweep", side_effect=AssertionError):
            for argv, word in ((("causal", "--run", "/bin/ls"), "up to 214 times"), (("scaling", "--threads", "1..8", "--run", "/bin/ls", "{n}"), "48 times"), (("sweep", "b=1,2", "--run", "/bin/ls", "{b}"), "10 times")):
                code, _, err = self.ask(*argv)
                self.assertEqual(code, 1)
                self.assertIn(word, " ".join(err.split()))
                self.assertIn("Nothing was run", " ".join(err.split()))

    def test_refusals_say_what_to_do(self):
        for argv, word in ((("causal", "--repeat"), "--run last"), (("causal", "--repeat", "--run", "./nowhere"), "no program"), (("causal", "--faster", "0", "--repeat", "--run", "/bin/ls"), "1 to 95"),
                           (("scaling", "--repeat", "--run", "/bin/ls"), "Give either"), (("scaling", "--threads", "1..4", "--repeat", "--run", "/bin/ls"), "{n}"), (("sweep", "x", "--repeat", "--run", "/bin/ls"), "block=16..4096"),
                           (("experiments", "nope"), "no experiment")):
            code, _, err = self.ask(*argv)
            self.assertEqual((code, word in " ".join(err.split())), (1, True), (argv, err))


@unittest.skipUnless(MAC, "needs a Mac with clang")
class Library(unittest.TestCase):
    """The library in real programs. Shares inside one run hold on a busy Mac too: held time is a set part of the time the line ran."""

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp()
        cls.tools = causal.build()

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp)

    def make(self, name, source=None, *flags, compiler="clang", suffix=".c"):
        exe = Path(self.tmp) / name
        src = PLANTED / f"{name}.c"
        if source is not None:
            src = exe.with_suffix(suffix)
            src.write_text(source)
        subprocess.run([compiler, "-g", *(flags or ("-O2",)), str(src), "-o", str(exe)], check=True, capture_output=True)
        return str(exe)

    def test_one_thread_loses_exactly_what_its_line_took(self):
        exe = self.make("alone")
        _, log = causal.run(self.tools, [exe], self.tmp, "look", mode=causal.OBSERVE)
        seen = causal.look(log)
        self.assertEqual((seen["most"], log.end["clean"], log.end["dropped"], log.end["last"]), (1, 1, 0, 0))
        rows = causal.candidates(seen, "line", 4)
        self.assertEqual({r["line"] for r in rows if r["time"] > 0.05}, {line_of("alone.c", m) for m in ("first", "second", "third")})
        table, number = seen["code"].numbered("line")
        first = next(r for r in rows if r["line"] == line_of("alone.c", "first"))
        c, log = causal.run(self.tools, [exe], self.tmp, "e", mode=causal.TOTAL, table=table, line=number[first["key"]], faster=50)
        self.assertAlmostEqual(log.end["on_line"] / log.end["all"], 0.5, delta=0.06)
        self.assertAlmostEqual(log.end["last"] / log.end["on_line"], 0.5, delta=0.02)
        self.assertEqual(log.end["clean"], 1)

    def test_no_speed_up_holds_nobody(self):
        exe = self.make("pipeline")
        _, log = causal.run(self.tools, [exe], self.tmp, "e", mode=causal.TOTAL, table={}, line=0, faster=0)
        self.assertEqual((log.end["last"], log.end["clock"], log.end["clean"]), (0, 0, 1))

    def test_waiting_for_a_lock_is_seen_as_that(self):
        seen = causal.look(causal.run(self.tools, [self.make("locked")], self.tmp, "look", mode=causal.OBSERVE)[1])
        self.assertGreater(seen["waits"][causal.LOCK], 10 * max(seen["waits"][causal.OTHER], 1e-9))
        self.assertEqual({who and who[2] for who in seen["locks"]}, {"worker"})     # never main, which joins them: macOS waits for a thread as it does for a lock

    @unittest.skipUnless(shutil.which("rustc"), "there is no Rust here")
    def test_rust(self):
        src = Path(self.tmp) / "two.rs"
        src.write_text("""use std::sync::{Arc, Mutex};
#[inline(never)]
fn alone(mut x: u64) -> u64 { for _ in 0..200_000 { x = x.wrapping_mul(6364136223846793005).wrapping_add(1); x ^= x >> 7; } x }
#[inline(never)]
fn inside(mut x: u64) -> u64 { for _ in 0..200_000 { x = x.wrapping_mul(6364136223846793005).wrapping_add(3); x ^= x >> 9; } x }
fn main() {
    let all = Arc::new(Mutex::new(0u64));
    let t: Vec<_> = (0..3).map(|i| { let all = all.clone(); std::thread::spawn(move || for k in 0..200 { let x = alone(i + k); let mut s = all.lock().unwrap(); *s ^= inside(x); }) }).collect();
    for x in t { x.join().unwrap(); }
}
""")
        subprocess.run(["rustc", "-g", "-O", str(src), "-o", str(src.with_suffix(""))], check=True, capture_output=True, timeout=120)
        seen = causal.look(causal.run(self.tools, [str(src.with_suffix(""))], self.tmp, "look", mode=causal.OBSERVE)[1])
        self.assertEqual({r["function"] for r in causal.candidates(seen, "function", 2)}, {"two::alone", "two::inside"})
        self.assertEqual({who and who[1] for who in seen["locks"]}, {8})       # the closure that locks, never the join

    def test_marks_labels_children_and_exits(self):
        exe = self.make("marks", """
#include <dlfcn.h>
#include <pthread.h>
#include <stdint.h>
#include <stdlib.h>
#include <sys/wait.h>
#include <unistd.h>
struct counter { unsigned long count, backoff; };
struct hooks { uint32_t version; uint32_t (*name)(const char *, const char *, int); void (*begin)(uint32_t, int64_t), (*end)(uint32_t), (*frame)(uint32_t, int64_t), (*event)(uint32_t, int64_t); };
static volatile uint64_t sink;
__attribute__((noinline)) static void work(void) { uint64_t x = 1; for (int i = 0; i < 300000; i++) { x = x * 6364136223846793005ull + 1; } sink += x; }
static void *quiet(void *p) { usleep(20000); return p; }
int main(void) {
    struct counter *(*get)(int, const char *) = dlsym(RTLD_DEFAULT, "_coz_get_counter");
    const struct hooks *(*hooks)(void) = dlsym(RTLD_DEFAULT, "perf_label_hooks");
    struct counter *c = get ? get(1, "coz") : 0;
    const struct hooks *h = hooks ? hooks() : 0;
    uint32_t id = h ? h->name("step", "marks.c", 1) : 0;
    pthread_t t; pthread_create(&t, 0, quiet, 0);
    pid_t p = fork(); if (!p) _exit(0); waitpid(p, 0, 0);
    for (int i = 0; i < 1500; i++) { if (h) h->begin(id, INT64_MIN); work(); if (h) h->end(id); if (c) __atomic_add_fetch(&c->count, 1, __ATOMIC_RELAXED); }
    pthread_join(t, 0);
    exit(sink == 0);
}
""")
        _, log = causal.run(self.tools, [exe], self.tmp, "look", mode=causal.OBSERVE)
        self.assertEqual({(k, n) for k, n in log.points.values()}, {(1, "coz"), (2, "step"), (3, "step")})
        seen = causal.look(log)
        table, number = seen["code"].numbered("line")
        line = number[causal.candidates(seen, "line", 1)[0]["key"]]
        _, log = causal.run(self.tools, [exe], self.tmp, "e", mode=causal.MANY, table=table, lines=[line], speeds=[50], length=0.02)
        self.assertGreater(len(log.experiments), 3)
        for kind, name in (("rate", "coz"), ("latency", "step")):
            some = causal.visits_of(log, kind, name)
            self.assertTrue(all(e["visits"] > 0 for e in some if e["real"] > 0.02 / causal.R.TICK), some)
        for e in log.experiments:
            self.assertAlmostEqual(e["held"], e["on_line"] * e["faster"] / 100, delta=0.02 * e["real"])

    def test_what_cant_be_tried_is_said(self):
        with self.assertRaisesRegex(causal.Failed, "doesn't take the library"):
            causal.run(self.tools, ["/usr/bin/true"], self.tmp, "e", mode=causal.OBSERVE)
        with self.assertRaisesRegex(causal.Failed, "code 3"):
            causal.run(self.tools, [self.make("three", "int main(void) { return 3; }")], self.tmp, "e", mode=causal.OBSERVE)
        self.assertEqual(sorted(p.name for p in Path(self.tmp).glob("e.*")), [])

    def test_cpp_and_swift(self):
        cpp = self.make("many", "#include <thread>\n#include <mutex>\n#include <vector>\nstd::mutex m; unsigned long long s;\nint main() { std::vector<std::thread> v; for (int k = 0; k < 3; k++) v.emplace_back([] { for (int i = 0; i < 300; i++) { unsigned long long x = i;\n"
                        "for (int j = 0; j < 100000; j++) { x = x * 31 + j; asm volatile(\"\" : \"+r\"(x)); }\nstd::lock_guard<std::mutex> g(m); s += x; } }); for (auto &t : v) t.join(); return s == 0; }\n", "-O2", "-std=c++17", compiler="clang++", suffix=".cpp")
        seen = causal.look(causal.run(self.tools, [cpp], self.tmp, "look", mode=causal.OBSERVE)[1])
        self.assertEqual(causal.candidates(seen, "line", 1)[0]["line"], 6)
        if shutil.which("swiftc"):
            sw = self.make("swift", "@inline(never) func work(_ n: UInt64) -> UInt64 {\n    var x = n\n    for i in 0..<60_000_000 { x = x &* 31 &+ UInt64(i) ^ (x >> 3) }\n    return x\n}\nprint(work(UInt64(CommandLine.arguments.count)))\n", "-O", compiler="swiftc", suffix=".swift")
            seen = causal.look(causal.run(self.tools, [sw], self.tmp, "look", mode=causal.OBSERVE)[1])
            self.assertEqual(causal.candidates(seen, "line", 1)[0]["line"], 3)

    def test_quadratic_is_found_from_instructions(self):
        exe = self.make("quadratic")
        ns = [2000, 4000, 8000, 16000]
        got = [scaling.counted(self.tools, [exe, str(n)], self.tmp, {})["instructions"] for n in ns]
        f = scaling.fit_power(ns, got)
        self.assertTrue(1.5 < f["power"] <= 2.1, (f, got))


if __name__ == "__main__":
    unittest.main()
