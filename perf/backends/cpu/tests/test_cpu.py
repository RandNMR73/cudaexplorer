"""The CPU backend's own tests, from saved output: they need no counters, no compiler and no Mac."""
import json
import re
import subprocess
import sys
import tempfile
import unittest
from collections import Counter
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parent), str(HERE.parents[2])]
import collect  # noqa: E402
import explain  # noqa: E402
import flags  # noqa: E402
import pipeline  # noqa: E402
import source  # noqa: E402

COSTS = json.loads((HERE.parent / "costs/apple_m3.json").read_text())
CODE = pipeline.read((HERE / "saved/loops.txt").read_text())


def hot(name):
    return max((pipeline.analyse(r, COSTS) for r in pipeline.regions(name, CODE[name]) if r.loop), key=lambda r: len(r.ops))


class Pipeline(unittest.TestCase):
    def test_an_ordered_sum_is_a_chain(self):
        p = hot("average").parts
        self.assertGreater(p["dependency"], 3 * p["compute"])

    def test_a_vector_loop_is_only_work(self):
        r = hot("blend")
        self.assertEqual(r.lanes, 1)
        self.assertGreater(r.parts["compute"], 0.9 * r.core)

    def test_dividing_is_named(self):
        p = hot("scale").parts
        self.assertGreater(p["divide"], 3 * p["compute"])

    def test_parts_add_up(self):
        for name in ("average", "blend", "scale"):
            r = hot(name)
            self.assertAlmostEqual(sum(r.parts.values()), r.core, places=6)

    def test_bytes(self):
        for name, text, want in (("ldp", "q2, q3, [x9, #-0x20]", 32), ("ldrb", "w1, [x0], #0x1", 1), ("str", "s0, [x1]", 4), ("ld1.4s", "{ v0, v1 }, [x0]", 32), ("ldrsw", "x14, [x10]", 4)):
            self.assertEqual(pipeline.moved(pipeline.decode(0, name, text)), want, name)

    def test_a_store_to_a_moving_address_is_not_read_back(self):
        ops = [pipeline.decode(0, "ldr", "s0, [x0]"), pipeline.decode(4, "fadd", "s0, s0, s1"), pipeline.decode(8, "str", "s0, [x0], #0x4"), pipeline.decode(12, "b", "0x0")]
        self.assertLess(pipeline.simulate(ops, COSTS), 2)
        ops[2] = pipeline.decode(8, "str", "s0, [x0]")
        self.assertGreater(pipeline.simulate(ops, COSTS), 5)


    def test_whether_an_address_was_loaded_depends_on_the_order(self):
        table = [pipeline.decode(0, "ldr", "x9, [x0, x1, lsl #3]"), pipeline.decode(4, "add", "x1, x1, #0x1"), pipeline.decode(8, "b.ne", "0x0")]
        self.assertFalse(pipeline.chases(pipeline.Region("f", table, 0, 8, True)))
        chain = [pipeline.decode(0, "ldr", "x9, [x9]"), pipeline.decode(4, "subs", "x1, x1, #0x1"), pipeline.decode(8, "b.ne", "0x0")]
        self.assertTrue(pipeline.chases(pipeline.Region("f", chain, 0, 8, True)))

    def test_the_least_is_never_more_than_the_work(self):
        for name in ("average", "blend", "scale"):
            r = hot(name)
            self.assertLessEqual(pipeline.least(r, COSTS), r.ideal)
            self.assertGreater(pipeline.least(r, COSTS), 0)


class Advice(unittest.TestCase):
    def test_the_range_follows_the_price(self):
        a = explain._advice([{"id": "sync", "share": 0.9}, {"id": "branch", "share": 0.06}, {"id": "compute", "share": 0.04}], 1.0, {})
        self.assertEqual([x["cause"] for x in a], ["sync", "branch"])
        self.assertAlmostEqual(a[0]["predicted"]["low"], 0.07)
        self.assertAlmostEqual(a[0]["predicted"]["high"], 0.64)
        a = explain._advice([{"id": "sync", "share": 0.9}], 1.0, {}, clock=0.5)
        self.assertAlmostEqual(a[0]["predicted"]["low"], 0.035)


class Samples(unittest.TestCase):
    def test_only_neighbours_on_one_core_count(self):
        rows = collect.parse((HERE / "saved/samples.xml").read_bytes())
        self.assertEqual([(x.core, x.pcore) for x in rows], [(4, True), (4, True), (0, False), (4, True)])
        rec = collect.Recording(("FIXED_CYCLES", "FIXED_INSTRUCTIONS", "E"), rows, "", 0)
        self.assertEqual([d for _, _, d in rec.steps(1000)], [{"FIXED_CYCLES": 4000, "FIXED_INSTRUCTIONS": 7000, "E": 20}])


class Causes(unittest.TestCase):
    def split(self, cycles, places=None, missed=(), **counts):
        class Lines:
            def find(self, addr):
                return ("blend.c", 5)

        class Prog:
            lines = Lines()

            def analyse(self, r):
                return r
        r = hot("blend")
        g = explain.Group(("blend", 0, 1), {1: (r, 10)}, Counter({**dict.fromkeys(explain.EVENTS, 0), "FIXED_INSTRUCTIONS": 10**6, "FIXED_CYCLES": cycles, **counts}), cycles)
        explain._explain(g, Prog(), places or {}, COSTS, False, missed)
        return g.split

    def test_waiting_without_evidence_stays_unexplained(self):
        self.assertLess(sum(self.split(2 * 10**6).values()), 0.25)

    def test_a_count_buys_only_what_it_costs(self):
        s = self.split(2 * 10**6, BRANCH_MISPRED_NONSPEC=20000)
        price = 20000 * COSTS["mispredict"] / 2e6
        self.assertGreaterEqual(s["branch"], price * 0.999)
        self.assertLessEqual(s["branch"], price * 1.051)

    def test_a_gap_after_a_wrong_guess_is_not_the_front_ends(self):
        quiet = self.split(2 * 10**6, BRANCH_MISPRED_NONSPEC=20000, MAP_DISPATCH_BUBBLE=int(20000 * COSTS["refill"]))
        self.assertLess(quiet.get("frontend", 0), 0.001)
        self.assertAlmostEqual(self.split(2 * 10**6, MAP_DISPATCH_BUBBLE=800000)["frontend"], 0.41, places=1)

    def test_a_line_the_replay_missed_gets_no_rate(self):
        seen = {("blend.c", 5): Counter(n=1000, l1=500, l2=500, bytes=16000, read1=500)}
        misses = {"L1D_CACHE_MISS_LD_NONSPEC": 10**5}
        self.assertGreater(self.split(10**7, seen, **misses)["memory"], 0.5)
        self.assertLess(self.split(10**7, seen, {("blend.c", 5)}, **misses).get("memory", 0), 0.001)
        self.assertLess(self.split(10**7, {("blend.c", 9): seen["blend.c", 5]}, **misses).get("memory", 0), 0.001)

    def test_kernel_time_is_the_systems_and_no_more(self):
        t = explain.Thread(1, 0, 1000, 1000.0, 10**6, 10**6, 0, kernel=300.0, shares={("outside",): 1.0})
        got = explain._per_thread(t, {}, COSTS, False)
        self.assertEqual((got["system"], got["unexplained"]), (300.0, 700.0))

    def steps(self, each, **thread):
        """What _steps makes of a hundred steps of 1,000 instructions, and the thread they are from."""
        def step(i):
            a, b = (collect.Sample((2 * i + k) * 10**6, 1, "main", 4, True, 64, ()) for k in (0, 1))
            return a, b, {"FIXED_CYCLES": each(i), "FIXED_INSTRUCTIONS": 1000}
        t = explain.Thread(1, 0, 10**9, 1e9, **thread)
        rec, prog = mock.Mock(steps=lambda micros: [step(i) for i in range(100)]), mock.Mock(find=lambda pc: (None, ("walk", 0, 1)))
        groups, dropped = explain._steps(rec, 1000, {1: t}, prog, 0)
        return t, groups["walk", 0, 1], dropped

    def test_another_programs_steps_are_left_out_even_when_part_of_it_ran_on_efficiency_cores(self):
        _, g, dropped = self.steps(lambda i: 5000 if i % 4 else 500, ins=10**6, cyc=750000 * 5 + 250000 * 3, cyc_e=250000 * 3, ins_e=250000)
        self.assertAlmostEqual(g.counts["FIXED_CYCLES"] / g.counts["FIXED_INSTRUCTIONS"], 5, places=2)
        self.assertGreater(dropped, 0.2)
        self.assertEqual(g.unchecked, 0)

    def test_steps_that_dont_fit_the_exact_counts_are_unexplained(self):
        for name, each, thread, least in (("they disagree", lambda i: 2000, {"cyc": 5 * 10**6, "cyc_e": 0}, 0.59),
                                          ("it hardly ran on these cores", lambda i: 5000, {"cyc": 5 * 10**6, "cyc_e": 48 * 10**5, "ins_e": 960000}, 1.0)):
            with self.subTest(name):
                t, g, _ = self.steps(each, ins=10**6, **thread)
                self.assertGreaterEqual(g.unchecked, least)
                g.split = {"memory": 0.7 * (1 - g.unchecked), "dependency": 0.3 * (1 - g.unchecked)}
                t.kernel = 1e9                      # none of it may pass for the system's own time either
                got = explain._per_thread(t, {g.key: g}, COSTS, False)
                self.assertGreaterEqual(got["unexplained"] / 1e9, least)
                self.assertAlmostEqual(sum(got.values()), 1e9, delta=1)

    def test_never_more_than_all_of_it(self):
        self.assertLessEqual(sum(self.split(3 * 10**5, BRANCH_MISPRED_NONSPEC=10**5, L2_TLB_MISS_DATA=10**5).values()), 1.0001)


class Files(unittest.TestCase):
    def test_flags(self):
        self.assertEqual(source.check_flags(None), ["-O3", "-mcpu=native"])
        for bad in ("-fplugin=x.dylib", "-o/tmp/x", "@args", "-Xclang", "-B/tmp", "-Wl,-e,x;y"):
            with self.assertRaises(source.Refused):
                source.check_flags([bad])
        for good in ("-DNAME=\"a b\"", "-UNDEBUG", "-Os", "-isystem/a b", "-std=c++17", "-fno-rtti"):
            self.assertIn(good, source.check_flags([good]))
        self.assertNotIn("-mcpu=native", source.check_flags(["-O2"], project=True))

    def project(self, entries):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name).resolve() / "my shop"
        for d in (".git", "build", "src", "include"):
            (root / d).mkdir(parents=True)
        (root / "src/a.cpp").write_text("int f(int x) { return x; }\n")
        (root / "build/compile_commands.json").write_text(json.dumps(entries))
        return root, root / "src/a.cpp"

    def test_a_projects_own_flags(self):
        for how in ({"command": "ccache clang++ -I../include -DN='a b' -O2 -std=c++17 -Wall -Xclang -x -MD -MF a.d -o a.o -c ../src/a.cpp"},
                    {"arguments": ["ccache", "clang++", "-I", "../include", "-D", "N=a b", "-O2", "-std=c++17", "-Xclang", "-c", "../src/a.cpp"]}):
            root, file = self.project([{"directory": ".", "file": "../src/a.cpp", **how}])
            got, notes = flags.choose(file)
            self.assertEqual([Path(x[2:]).resolve() if x.startswith("-I") else x for x in got], [root / "include", "-DN=a b", "-O2", "-std=c++17"])
            self.assertIn("compile_commands.json gives", notes[0])
            self.assertIn("-Xclang", notes[1])
            self.assertEqual(flags.choose(file, "-O1 -std=c++20")[0][-2:], ["-O1", "-std=c++20"])        # the person's come last, so they win

    def test_a_file_its_project_does_not_list(self):
        root, file = self.project([{"directory": ".", "file": "../src/b.cpp", "command": "clang++ -O1 -c ../src/b.cpp"}])
        got, notes = flags.choose(file, "-std=c++17")
        self.assertEqual(got, ["-O3", "-std=c++17", "-mcpu=native"])
        self.assertIn("doesn't list a.cpp", notes[0])
        for broken in ("{", "[1, {}]", '[{"file": "../src/a.cpp", "command": "clang \\"-O2"}]'):
            (root / "build/compile_commands.json").write_text(broken)
            self.assertIn("-O3", flags.choose(file, "-std=c++17")[0])

    def test_a_program_that_failed_is_told_as_that(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp).resolve()
            (tmp / "in").mkdir()
            for f in ("a.c", "data.txt"):
                (tmp / f).write_text("")
            s = source.Subject(tmp / "a.c", None, ["-O3"])
            b = source.Built(tmp / "in", tmp / "in/run", None, [], s)
            (tmp / "in/perf-opens").write_text("data.txt\nnone.txt\n/dev/tty\n")
            for code, words in ((3, "with an error, code 3"), (65, "code 65"), (-11, "")):
                with mock.patch.object(source, "call", return_value=(code, "@perf 1\n", "can't open data.txt\n")), self.assertRaises(source.Failed) as got:
                    source.run(b, "run")
                said = str(got.exception)
                self.assertIn(words, said)
                self.assertIn("The last it said: can't open data.txt.", said)
                self.assertIn(f"asked for {tmp / 'data.txt'}, which", said)
                self.assertRegex(said, r"`cd .* && python3 .*explorer\.py why --on cpu --run \./a`")
            (tmp / "in/perf-opens").unlink()
            with mock.patch.object(source, "call", return_value=(-5, "", "")), self.assertRaises(source.Failed) as got:         # a crash, and no data missing
                source.run(b, "run")
            self.assertIn("SIGTRAP", str(got.exception))
            self.assertRegex(str(got.exception), r"`cd .* -fsanitize=address,undefined \./a\.c -o a && \./a`")

    def test_thread_lines(self):
        t, slide = explain._threads("out\n@perf image 64\n@perf thread 5 10 110 90 1000 400 100 50 7 3 2 1 0 25\n@perf span 5 l 20 27\n")
        self.assertEqual(t[5].kernel, 25)
        self.assertEqual((slide, t[5].ins, t[5].cyc, t[5].cyc_e, t[5].locks, t[5].spans), (64, 1100, 450, 50, 2, [("l", 20, 27)]))


PHASES = """#include <stdio.h>
enum { N = 1 << 22 };
static unsigned next[N], small[1024];
static unsigned step(unsigned at) { for (int i = 0; i < 2000000; i++) at = next[at] ^ 1; return at; }
int main(void) {
  for (unsigned i = 0; i < N; i++) next[i] = (i * 2654435761u + 1) & (N - 1);
  for (long k = 0; k < 150000000; k++)
    small[k * 7 & 1023] += (unsigned)k;
  unsigned at = small[3] & (N - 1);
  for (long k = 0; k < 6000000; k++)
    at = next[at];
  printf("%u", step(at));
}
"""


@unittest.skipUnless(sys.platform == "darwin", "it builds and runs a program for this Mac")
class Replay(unittest.TestCase):
    def test_a_loop_behind_a_long_preparation_is_seen_when_asked_for(self):
        import costs
        walk, fill, step = ("phases.c", 11), ("phases.c", 8), ("phases.c", 4)
        with tempfile.TemporaryDirectory(prefix="perf-test-") as d:
            f = Path(d) / "phases.c"
            f.write_text(PHASES)
            b = source.build(source.Subject(f, None, ["-O2"]), Path(d), costs.chip())
            lines = source.Lines(b.tmp / "probe.dSYM")
            first = explain._places(source.run(b, b.probe, (), 25), lines)
            again = explain._places(source.run(b, b.probe, (), 25, lines.spans({walk})), lines)
            exe = b.focus({step})
            table = source.Lines(exe.with_suffix(".dSYM"))
            alone = explain._places(source.run(b, exe, (), 25, table.spans({step})), table)
        self.assertGreater(first[fill]["n"], 10**6)
        self.assertLess(first[fill]["l1"] / first[fill]["n"], 0.01)
        self.assertGreater(again[walk]["l1"] / again[walk]["n"], 0.8)
        self.assertGreater(again[walk]["n"], 10**5)
        self.assertGreater(alone[step]["n"], 10**5)
        self.assertEqual([k for k, v in alone.items() if v["n"]], [step])
        self.assertNotIn(fill, {k for k, v in again.items() if v["l1"] > 0.5 * v["n"]})


STEPS = """#include <stddef.h>
unsigned gather(const unsigned *values, const unsigned char *order, size_t count) {
  unsigned total = 0;
  for (size_t i = 0; i < count; i++)
    total += values[order[i]];
  return total;
}
"""


def recorded(cmd, names, micros=1000, limit=20, cwd=None, ran=lambda: None, **_):
    """Stands in for Xcode's recorder only: the program really runs, and the samples are made up, all in the longest loop of the test's own code."""
    out = subprocess.run([*map(str, cmd)], cwd=cwd, capture_output=True, text=True, timeout=limit + 25).stdout
    ran()
    loops = [r for f, o in pipeline.disassemble(cwd / "run").items() if o and not f.startswith(("perf_", "__", "0x")) for r in pipeline.regions(f, o) if r.loop]
    r = max(loops, key=lambda r: (r.function.strip("_") == "gather", len(r.ops)))      # a function on its own has the harness around it
    tid, slide = (int(re.search(rf"^@perf {w} (\d+)", out, re.M)[1]) for w in ("(?:phase|thread)", "image"))
    names = (*collect.FIXED, *(n for n in names if n not in collect.FIXED))
    each = {"FIXED_CYCLES": 2 * 10**6, "FIXED_INSTRUCTIONS": 10**6}
    samples = [collect.Sample(i * micros * 1000, tid, "main", 4, True, r.lo + slide, tuple(i * each.get(n, 0) for n in names)) for i in range(2000)]
    return collect.Recording(names, samples, out, 0)


@unittest.skipUnless(sys.platform == "darwin", "it builds and runs a program for this Mac")
class Whole(unittest.TestCase):
    """All of why() on the path that records, with the build, the inputs, the timing and the replay as they are."""

    def why(self, code, function, recorder=recorded):
        from backends import Request
        with tempfile.TemporaryDirectory(prefix="perf-test-") as d, mock.patch.object(collect, "record", side_effect=recorder) as record, \
                mock.patch.object(explain, "_explain", side_effect=explain._explain) as explained:
            f = Path(d) / "steps.c"
            f.write_text(code)
            r = explain.why(Request(f, function, options={"record": 1}))
        self.assertTrue(record.called)
        self.assertNotIn("couldn't be replayed", " ".join(r["caveats"]))
        return r, explained.call_args[0][2]

    def test_a_function_on_its_own(self):
        r, places = self.why(STEPS, "gather")
        self.assertGreater(places["steps.c", 5]["n"], 1000)
        self.assertIn(5, [x["line"] for x in r["lines"]])
        self.assertTrue(r["causes"])

    def test_a_loop_is_not_taken_for_the_one_beside_it(self):
        """level.c: the vector loop and the one for leftover elements have the same lines, instructions and cycles. Only what they move differs."""
        from backends import Request
        from costs import chip, costs
        s = source.subject(Request(HERE.parent / "planted/level.c", "level"))
        with tempfile.TemporaryDirectory(prefix="perf-test-") as d:
            b = source.build(s, Path(d), chip())
            replay = source.choose_inputs(s, b, {}, chip())
            prog, places = explain.Program(b, costs()), explain._places(replay, source.Lines(b.tmp / "probe.dSYM"))
        n = next(p.value for p in s.params if p.role == "length")
        vector, single = (next(r for r in prog.regions if r.loop and r.inner and any(o.data.endswith("x4") for o in r.ops) == v) for v in (True, False))
        size, cycles = len(vector.ops), prog.analyse(vector).core
        self.assertEqual((len(single.ops), prog.analyse(single).core), (size, cycles))
        self.assertIs(explain._closed(s, prog, places, cycles / size, n / 4 * size), vector)
        self.assertIs(explain._closed(s, prog, places, cycles / size, n * size), single)
        self.assertIsNone(explain._closed(s, prog, places, cycles / size, n / 2 * size))        # some of both
        prog.regions.append(vector)                                                             # two that fit
        self.assertIsNone(explain._closed(s, prog, places, cycles / size, n / 4 * size))

    def test_the_first_cache_is_only_mentioned_when_lengths_were_picked_to_fit_it(self):
        columns = ("float table[1024][2048];\n"                    # 8 MB of its own, and no arguments
                   "float columns(void) { float s = 0; for (int j = 0; j < 2048; j++) for (int i = 0; i < 1024; i++) s += table[i][j]; return s; }\n")
        for code, function, noted in ((STEPS, "gather", True), (columns, "columns", False)):
            with self.subTest(function):
                r, _ = self.why(code, function)
                self.assertEqual(any("fit in the first cache" in x for x in r["caveats"]), noted)

    def test_samples_that_dont_fit_are_not_an_answer(self):
        def slower(*a, **k):
            rec = recorded(*a, **k)
            for x in rec.samples:
                x.counts = (x.counts[0] * 20, *x.counts[1:])
            return rec
        r, _ = self.why(STEPS, "gather", slower)
        self.assertGreater(r["unexplained"], 0.5)
        self.assertFalse(r["target"]["reliable"])
        self.assertTrue(r["answer"].startswith("Not reliable"))

    def test_a_program(self):
        r, places = self.why(PHASES, None)
        self.assertGreater(places["steps.c", 8]["n"], 10**6)


if __name__ == "__main__":
    unittest.main()
