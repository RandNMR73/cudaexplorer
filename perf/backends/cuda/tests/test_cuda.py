"""The GPU backend without a GPU, an account or a network. Run: python3 -m unittest perf/backends/cuda/tests/test_cuda.py"""
import gzip
import json
import sys
import tempfile
import unittest
from pathlib import Path

try:
    import tomllib
except ImportError:            # before Python 3.11; the tool itself doesn't need it
    tomllib = None

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parents[2]), str(HERE.parent)]
import cuda_explain as explain  # noqa: E402
import cuda_plan as plan  # noqa: E402
import cuda_program  # noqa: E402
import cuda_run  # noqa: E402
import cuda_stages  # noqa: E402
import cuda_studio  # noqa: E402
import cuda_timeline  # noqa: E402
import cuda_waits as waits  # noqa: E402
import energy  # noqa: E402
import record  # noqa: E402


def launch(src, given=None, function=None):
    k = plan.pick(src, function)
    got = plan.launch(k, given)
    if tomllib is None:
        raise unittest.SkipTest("reading a plan back needs Python 3.11")
    return tomllib.loads(got["toml"]), got


def row(text, executed=100, threads=None, samples=0, **stalls):
    ni = sum(stalls.values())
    return {"text": text, "executed": executed, "threads": 32 * executed if threads is None else threads, "samples": samples or ni,
            "not_issued": ni, "stall_ni": stalls}


BASE = {"elapsed": 1000, "sm_active_max": 1000, "sm_active": 1000, "smsp_active": 1000, "issue": 0.5, "dram_pct": 0, "l1_hit_pct": 0, "l2_hit_pct": 100}


class Launch(unittest.TestCase):
    def test_a_plain_kernel_gets_arrays_and_a_grid_that_covers_them(self):
        t, got = launch('__global__ void f(const float* x, float *y, float a, int n) { int i = blockIdx.x*blockDim.x+threadIdx.x; if (i<n) y[i]=a*x[i]; }')
        self.assertEqual(t["grid"][0] * t["block"][0], t["args"]["n"])
        self.assertEqual((t["args"]["x"]["fill"], t["args"]["y"]["fill"], t["args"]["x"]["n"]), ("randn", "zero", t["args"]["n"]))
        self.assertTrue(any("n = " in m for m in got["made_up"]))

    def test_what_the_person_said_is_used_and_not_called_made_up(self):
        t, got = launch("__global__ void f(float* y, int n) { y[threadIdx.x + blockIdx.x * blockDim.x] = n; }", {"n": 1024, "block": 128})
        self.assertEqual((t["args"]["n"], t["args"]["y"]["n"], t["grid"][0], t["block"][0]), (1024, 1024, 8, 128))
        self.assertFalse([m for m in got["made_up"] if m.startswith(("n =", "block"))])
        with self.assertRaisesRegex(plan.CannotLaunch, "no argument m"):
            launch("__global__ void f(float* y, int n) {}", {"m": 1})

    def test_an_index_array_stays_inside_the_other(self):
        t, _ = launch("__global__ void f(const float* x, const int* idx, float* y, int n) { int i = blockIdx.x*blockDim.x+threadIdx.x; y[i] = x[idx[i]]; }")
        self.assertEqual(t["args"]["idx"]["fill"], "perm")

    def test_a_loop_bound_is_never_random_bytes(self):
        t, _ = launch("__global__ void f(const int* len, float* y, int n) { int i = blockIdx.x*blockDim.x+threadIdx.x; for (int k = 0; k < len[i]; k++) y[i] += k; }")
        self.assertEqual(t["args"]["len"]["fill"], "randint")
        self.assertLess(t["args"]["len"]["hi"], t["args"]["n"])

    def test_two_sides_make_a_grid_of_two(self):
        t, _ = launch("__global__ void f(const float* a, float* b, int rows, int cols) { int x = blockIdx.x*blockDim.x+threadIdx.x, y = blockIdx.y*blockDim.y+threadIdx.y; b[y*cols+x] = a[y*cols+x]; }")
        self.assertEqual((t["block"], t["grid"], t["args"]["a"]["n"]), ([16, 16, 1], [128, 128, 1], 2048 * 2048))

    def test_an_array_of_structs_is_filled_whole(self):
        t, _ = launch("struct P { float a[3], b; double d; }; __global__ void f(const P* p, float* y, int n) { y[0] = p[0].b; }", {"n": 10})
        self.assertEqual(t["args"]["p"]["n"], 10 * 24 // 4)

    def test_an_array_of_structs_is_cast_and_no_line_moves(self):
        src = "struct P { float a, b; };\n__global__ void f(const P* p, P *q,\n  int n)\n{\n  q[0] = p[n];\n}\n"
        text, casts = plan.bindable(src, plan.pick(src))
        self.assertIn("f(const float* p_floats, float *q_floats,", text)
        self.assertIn("{ const P* p = reinterpret_cast<const P*>(p_floats); P* q = reinterpret_cast<P*>(q_floats);\n", text)
        self.assertEqual((len(text.splitlines()), len(casts)), (len(src.splitlines()), 2))
        same = "__global__ void f(const float* p, int n) {}"
        self.assertEqual(plan.bindable(same, plan.pick(same)), (same, []))

    def test_the_words_for_what_cannot_be_launched(self):
        for src, words in (("int main() {}", "no __global__"), ("__global__ void a(int n) {} __global__ void b(int n) {}", "Name one"),
                           ("template <class T> __global__ void a(T* x) {}", "template"), ("__global__ void a(float** x) {}", "can't be made up")):
            with self.assertRaisesRegex(plan.CannotLaunch, words):
                launch(src, function="a" if "template" in src or "**" in src else None)

    def test_comments_and_strings_are_not_code(self):
        self.assertEqual([k["name"] for k in plan.kernels('// __global__ void no(int n) {}\n/* { */ __global__ void yes(int n) { }')], ["yes"])
        self.assertEqual(plan.kernels("\n\n__global__\nvoid f(int n) {\n}\n")[0]["line"], 4)


    def test_blocks_that_wait_for_each_other_all_fit_at_once(self):
        for f in sorted((HERE.parent / "planted/mega").glob("*.cu")):
            text, _, got = plan.read(f)
            meets = "meet(" in text
            self.assertEqual(got["grid"] == [58, 1, 1], meets, f.name)
        for f in sorted((HERE.parent / "planted").glob("*.cu")):
            self.assertIsNone(plan.MEETS.search(plan.plain(f.read_text())), f.name)


class Account(unittest.TestCase):
    def total(self, got):
        self.assertAlmostEqual(sum(got["causes"].values()) + got["unexplained"], 1, 6)
        return got

    def test_every_cycle_is_counted_once(self):
        got = self.total(explain.account({**BASE, "sm_active_max": 900, "sm_active": 600, "smsp_active": 500}, [row("FFMA R1, R2, R3, R4 ;", samples=20, wait=10)]))
        c = got["causes"]
        for k, v in {"launch": .1, "imbalance": .3, "occupancy": .1, "compute": .25, "dependency": .25}.items():
            self.assertAlmostEqual(c[k], v, 6, k)

    def test_a_counter_and_the_samples_that_disagree_leave_time_unexplained(self):
        got = self.total(explain.account({**BASE, "issue": 0.5}, [row("FFMA R1, R2, R3, R4 ;", samples=10, wait=8)]))
        self.assertAlmostEqual(got["unexplained"], 0.3, 6)

    def test_reasons_without_a_cause_stay_unexplained(self):
        got = self.total(explain.account(BASE, [row("FFMA R1, R2, R3, R4 ;", samples=20, misc=5, something_new=5)]))
        self.assertAlmostEqual(got["unexplained"], 0.5, 6)

    def test_lanes_that_sat_out_are_divergence(self):
        got = self.total(explain.account({**BASE, "issue": 1.0}, [row("FFMA R1, R2, R3, R4 ;", threads=1600, samples=10)]))
        self.assertAlmostEqual(got["causes"]["divergence"], 0.5, 6)

    def test_a_wait_belongs_to_the_instruction_it_waits_for(self):
        rows = [row("LDG.E R4, [R2] ;"), row("ATOMG.ADD R9, [R2], R5 ;"), row("FADD R5, R4, R4 ;", samples=20, long_sb=10)]
        got = self.total(explain.account(BASE, rows))
        self.assertIn("l1_miss", got["by_row"][0])
        rows[2]["text"] = "IADD3 R5, R9, R9, RZ ;"
        self.assertAlmostEqual(explain.account(BASE, rows)["by_row"][1]["sync"], 0.5, 6)

    def test_a_busy_unit_is_work_unless_it_is_a_slow_one(self):
        self.assertAlmostEqual(explain.account(BASE, [row("IADD3 R1, R2, R3, RZ ;", samples=20, math=10)])["causes"]["compute"], 1, 6)
        self.assertAlmostEqual(explain.account(BASE, [row("DMUL R2, R2, R4 ;", samples=20, math=10)])["causes"]["divide"], 0.5, 6)

    def test_a_kernel_nobody_sampled_is_not_explained_by_guessing(self):
        got = self.total(explain.account(BASE, [row("FFMA R1, R2, R3, R4 ;")]))
        self.assertAlmostEqual(got["unexplained"], 0.5, 6)


SAVED = json.loads(gzip.decompress((HERE / "replies_l4.json.gz").read_bytes()))     # real replies from an L4, cut to the fields used here


class FakeStudio:
    gpu = "L4"

    def call(self, tool, **_):
        return {"version_id": "v1", "nvcc_flags": ["--use_fast_math"]}


def saved_record(name, lost=(), marks=None):
    s = SAVED[name]
    job = cuda_run.Launch(FakeStudio(), HERE.parent / "planted" / f"{name}.cu")
    got = {k: (None, "the studio said no") if k in lost else (s[k], None) for k in ("run", "trace", "ktime", "lines")}
    got["tables"] = {k: ({"text": v}, None) for k, v in s["tables"].items()}
    if marks:
        got["stages"] = (marks, None)
    return cuda_run.record(job, cuda_run.explain_replies(job, got, "L4"), "L4", {"inputs": {}, "generated": True})


class Answers(unittest.TestCase):
    def test_real_replies_give_a_valid_record_with_the_right_cause(self):
        for name, cause, line in (("particles", "memory", 5), ("gain", "divide", 6), ("leftover", "imbalance", None)):
            rec = saved_record(name)
            self.assertEqual(record.problems(rec), [], name)
            self.assertEqual(record.main_cause(rec), cause, name)
            if line:
                self.assertEqual(rec["lines"][0]["line"], line, name)
            self.assertEqual(len(rec["units"]), 58)
            self.assertTrue(any("counters were not read" in c for c in rec["caveats"]))

    def test_the_limit_is_what_the_traced_addresses_ask_for(self):
        rec = saved_record("particles")         # 4 Mi floats read out of 64-byte records, at 300 GB/s
        self.assertAlmostEqual(rec["limit"]["value"], (1 << 24) / 300e9 * 1e6, places=2)

    def test_the_boards_power_is_the_kernels_only_when_the_kernel_fills_it(self):
        # the power block is one that studio/recorded holds, of an RTX 5070 in KernelScope's phased runs
        real = {"busy": 1.0, "energy_per_launch_mj": 3.104516, "max_w": 150.5, "mean_w": 148.4, "state": "sampled", "throttle": ["sw_power_cap"]}
        b = {"median_us": 20.92, "min_us": 20.8, "max_us": 21.2, "sm_clock_mhz": 2490.0, "power": real}
        e = cuda_run.used(b)
        self.assertEqual(energy.problems(e), [])
        self.assertAlmostEqual(e["joules"], 3.104516e-3)
        self.assertEqual((e["kind"], e["watts"]["peak"], e["throttle"], "lines" in e), ("measured", 150.5, ["sw_power_cap"], False))
        plain = {k: v for k, v in real.items() if k != "energy_per_launch_mj"}
        self.assertAlmostEqual(cuda_run.used({**b, "power": plain})["joules"], 148.4 * 20.92e-6)
        for p, want in (({**plain, "busy": 0.05}, "only 5%"), ({"unavailable": "no pynvml"}, "no pynvml"), (None, "doesn't have"), ({"busy": 1.0, "n": 2}, "too few readings")):
            e = cuda_run.used({**b, "power": p})
            self.assertEqual((e["kind"], e["joules"], energy.problems(e)), ("unknown", None, []))
            self.assertIn(want, e["needs"])
        self.assertEqual(saved_record("gain")["energy"]["kind"], "unknown")        # these replies are from before the power was kept

    def test_what_could_not_be_measured_is_unexplained_and_says_why(self):
        rec = saved_record("particles", lost=("ktime", "trace"))
        self.assertEqual((rec["causes"], rec["unexplained"], record.problems(rec)), ([], 1.0, []))
        self.assertIsNone(record.main_cause(rec))
        self.assertTrue(any("the studio said no" in c for c in rec["caveats"]))
        partly = saved_record("particles", lost=("ktime",))
        self.assertEqual(record.problems(partly), [])
        self.assertGreater(partly["unexplained"], 0.9)

    def test_a_trace_that_was_cut_scales_only_what_repeats(self):
        rec = lambda row: {"row": row, "sass": "FADD R1, R1, R2", "dest": "R1", "mask": 0xFFFF}
        got = waits.trace({"page": {"warp": 0, "records": [rec(0), rec(1), rec(2), rec(1), rec(2)]}, "sasstrace": {"traces": [{"warp": 0, "total": 21}]}})
        self.assertEqual((got["instructions"], got["lanes"], got["by_row"][0], got["whole"]), (21, 0.5, 1, False))
        self.assertAlmostEqual(sum(got["by_row"].values()), 21)

    def test_the_cache_keeps_what_is_written_until_it_is_full(self):
        self.assertEqual(waits.from_memory(100, 48 << 20, "L4"), 100)
        self.assertEqual(waits.from_memory(100, (48 << 20) + 7, "L4"), 107)


class Stages(unittest.TestCase):
    """Made-up ticks: four warps, each on its own SM, of which the last runs ten times as long in its second stage."""
    WARPS = [{"warp": i, "sm": i, "t_entry": 0, "t_exit": 1000 if i == 3 else 100} for i in range(4)]
    TICKS = [{"warp": i, "name": n, "fire": 0, "t": t} for i in range(4) for n, t in (("a", 10), ("b", 50))]

    def rows(self, waits=(), launched=4):
        return {r["name"]: r for r in cuda_stages.explain(cuda_stages.timeline("k", self.TICKS, self.WARPS, waits, 2040, launched))}

    def test_a_stage_runs_from_its_mark_to_the_next_or_the_exit(self):
        rows = self.rows()
        self.assertAlmostEqual(rows["a"]["share"], 0.04)
        self.assertAlmostEqual(rows["b"]["share"], (3 * 50 + 950) / 4000)
        self.assertAlmostEqual(rows["b"]["saves"]["low"], 0.475)

    def test_a_timed_barrier_wait_is_sync_inside_its_stage(self):
        rows = self.rows([{"warp": 0, "t": 90, "wait": 30}])
        self.assertEqual([c["id"] for c in rows["b"]["causes"]], ["sync"])
        self.assertAlmostEqual(rows["b"]["share"] * rows["b"]["causes"][0]["share"], 30 / 4000)
        self.assertEqual(rows["a"]["causes"], [])

    def test_clocks_that_cannot_be_lined_up_leave_shares_and_claim_no_saving(self):
        warps = [{**w, "cy": w["t_exit"], "t_entry": None, "t_exit": None} for w in self.WARPS]
        ticks = [{**t, "at": t["t"], "t": None} for t in self.TICKS]
        line = cuda_stages.timeline("k", ticks, warps, [], 2040, 4)
        self.assertFalse(line.aligned)
        self.assertEqual({r["saves"] for r in cuda_stages.explain(line)}, {None})

    def test_the_record_keeps_every_stage_over_time(self):
        """The marks are made up; the rest of the replies are real."""
        for warps, aligned in ((self.WARPS, True), ([{**w, "cy": w["t_exit"], "t_entry": None, "t_exit": None} for w in self.WARPS], False)):
            ticks = self.TICKS if aligned else [{**t, "at": t["t"], "t": None} for t in self.TICKS]
            rec = saved_record("particles", marks={"ticks": ticks, "warps": warps, "waits": [], "overhead": 1.02})
            self.assertEqual(record.problems(rec), [])
            self.assertEqual(rec["timeline"]["aligned"], aligned)
            self.assertEqual({s["name"] for s in rec["spans"]}, {"before the first mark", "a", "b"})
            self.assertEqual({u["parent"] for u in rec["units"] if u["kind"] == "warp"}, {f"SM {i}" for i in range(4)})
        self.assertNotIn("timeline", saved_record("particles"))

    def test_no_saving_is_claimed_when_some_warps_were_not_captured(self):
        self.assertIsNone(self.rows(launched=400)["b"]["saves"])


# Made up, in microseconds from the program's start: 20 of start-up, 10 a launch call, 20 a kernel on one SM, 10 the program's own, 10 the watcher's, 40 a copy, 10 of
# nothing until the end. CUPTI's clock is 5,000,000 ns behind the other one.
AT = 5_000_000
LOG = "\n".join(("I\t20000\t5020000\t7", "D\t20000\t30000\t1\t7\tcudaLaunchKernel", "K\t30000\t50000\t1\t1x1x1\t32x1x1\tadd(float*)", "P\t1\t/work/a.py\t7\tstep",
                 "W\t60000\t70000", "C\t70000\t110000\t2\t2\t4000", "P\t2\t/work/a.py\t9\tstep", "E\t120000", "K\t5"))


def process(pid, parent, *rows, start=AT):
    """One process's file from cuda_calls.cpp. A row is (start us, end us, kind, name, with, line)."""
    text = [f"S\t{start}\t{pid}\t{parent}"]
    for a, b, kind, name, other, line in rows:
        text.append(f"B\t{AT + a * 1000}\t{AT + b * 1000}\t{pid}\t{kind}\t{name}\t0\t0\t{other}\t" + (f"/work/a.py\t{line}\tstep" if line else ""))
    return cuda_timeline.read_calls("\n".join(text), AT + 120_000)


class Programs(unittest.TestCase):
    def summary(self, *processes):
        return cuda_timeline.summary(cuda_timeline.read(LOG), 58, processes=processes or [process(7, 1)], begin=AT, end=AT + 120_000)

    def states(self, *processes):
        return {k: round(v * 1e6, 6) for k, v in self.summary(*processes)["states"].items()}

    def test_every_moment_is_counted_once(self):
        s = self.summary()
        self.assertEqual(self.states(), {"overhead": 40, "launch": 10, "kernel": 20, "own": 10, "copy": 40})
        self.assertAlmostEqual(s["startup"]["overhead"] * 1e6, 20)
        self.assertAlmostEqual(s["few"] * 1e6, 20 * 57 / 58)

    def test_a_wait_has_a_name_only_while_it_held_the_gpu_up(self):
        # the answer took from 45 to 60: 5 of it behind the kernel, 10 with nothing else moving
        s = self.summary(process(7, 1, (0, 15, "s", "read", "/work/data", 3), (45, 60, "n", "wait for an answer", "10.0.0.1:80", 5)))
        self.assertAlmostEqual(s["states"]["network"] * 1e6, 10)
        self.assertAlmostEqual(s["states"]["storage"] * 1e6, 15)
        self.assertAlmostEqual(s["states"]["overhead"] * 1e6, 15)
        net = next(o for o in s["waits"] if o["kind"] == "n")
        self.assertAlmostEqual(net["seconds"]["total"] * 1e6, 15)
        self.assertAlmostEqual(net["blocking"] * 1e6, 10)
        self.assertIsNone(net["seconds"]["p99"])

    def test_a_wait_for_a_helper_is_followed_to_its_end(self):
        wait = (50, 60, "p", "wait", "", 4)
        asks = process(8, 7, (51, 59, "n", "wait for an answer", "10.0.0.1:80", 30))
        got = self.states(process(7, 1, wait), asks)
        self.assertEqual((got["network"], got["overhead"]), (8, 32))       # the helper's other 2 were its own work
        self.assertNotIn("waiting", got)

    def test_a_slow_call_nobody_waited_for_is_not_blamed(self):
        behind = cuda_timeline.read_calls("\n".join((f"S\t{AT}\t7\t1", f"B\t{AT}\t{AT + 119_000}\t99\tn\twait for an answer\t0\t0\t10.0.0.1:80\t",
                                                    f"B\t{AT + 50_000}\t{AT + 60_000}\t7\tl\twait for a lock\t0\t0\t\t")), AT + 120_000)
        got = self.states(behind)
        self.assertNotIn("network", self.states(cuda_timeline.read_calls(f"S\t{AT}\t7\t1\nB\t{AT}\t{AT + 119_000}\t99\tn\trecv\t0\t0\tx\t", AT + 120_000)))
        self.assertEqual(got["network"], 10)        # it ended within a millisecond of the lock, so here it may have been what the lock waited for
        late = cuda_timeline.read_calls("\n".join((f"S\t{AT}\t7\t1", f"B\t{AT}\t{AT + 9_000_000}\t99\tn\trecv\t0\t0\tx\t", f"B\t{AT + 50_000}\t{AT + 60_000}\t7\tl\tlock\t0\t0\t\t")),
                                         AT + 120_000)
        self.assertEqual(self.states(late)["sync"], 10)

    def test_a_program_that_never_reaches_the_gpu_is_still_explained(self):
        s = cuda_timeline.summary({**cuda_timeline.read(""), "pid": 7}, 58, processes=[process(7, 1, (0, 100, "t", "sleep", "", 2))], begin=AT, end=AT + 120_000)
        self.assertEqual({k: round(v * 1e6) for k, v in s["states"].items()}, {"waiting": 100, "overhead": 20})

    def record(self, plain, wall=120e-6, *processes):
        with tempfile.TemporaryDirectory() as tmp:
            main = Path(tmp, "a.py").resolve()
            main.write_text("pass\n" * 10)
            got = {"summary": self.summary(*processes), "times": [[plain]], "wall": wall, "cold": plain, "user": 0.1, "system": 0.0}
            return cuda_program.record(got, ["python", "a.py"], main, main.parent, "L4", ["a.py"]), str(main)

    def test_the_record_fits_the_plain_run_and_leaves_the_watcher_out(self):
        rec, main = self.record(85e-6)        # 60 us of GPU work and 25 idle, where the recorded run had 50
        self.assertEqual(record.problems(rec), [])
        share = {c["id"]: c["share"] for c in rec["causes"]}
        self.assertAlmostEqual(share["transfer"], 40 / 85, places=4)
        self.assertAlmostEqual(share["launch"], 5 / 85, places=4)
        self.assertAlmostEqual(share["overhead"], 20 / 85, places=4)
        self.assertEqual(record.main_cause(rec), "transfer")
        self.assertEqual((rec["lines"][0]["file"], rec["lines"][0]["line"]), (main, 9))

    def test_a_recorded_run_that_was_quicker_is_explained_as_it_was(self):
        rec, _ = self.record(200e-6)
        self.assertAlmostEqual(sum(c["share"] for c in rec["causes"]), (110 - 20 / 58) / 110, places=3)
        self.assertIn("shares are of that run", rec["caveats"][0])

    def test_waits_are_in_the_record_with_their_line(self):
        rec, main = self.record(110e-6, 120e-6, process(7, 1, (50, 60, "n", "wait for an answer", "10.0.0.1:80", 5)))
        self.assertEqual(record.problems(rec), [])
        o = rec["operations"][0]
        self.assertEqual((o["cause"], o["with"], o["file"], o["line"]), ("network", "10.0.0.1:80", main, 5))
        self.assertAlmostEqual(o["blocking"], 10 / 110, places=4)
        self.assertIn(("network", 5), {(c["id"], r["line"]) for r in rec["lines"] for c in r["causes"]})

    def test_the_systems_own_work_and_pythons_have_names(self):
        got = self.states(process(7, 1, (0, 8, "m", "map memory", "", 3), (8, 14, "g", "collect garbage, generation 2", "", None), (50, 60, "i", "wait for Python's lock", "", 5)))
        self.assertEqual((got["system"], got["sync"]), (8, 10))
        self.assertEqual(got["overhead"], 40 - 8 - 10)          # garbage collection is the program's own work, and in the table by name

    def test_a_process_that_has_not_begun_to_run_is_the_systems_time(self):
        child = process(8, 7, start=AT + 57_000)
        got = self.states(process(7, 1, (50, 60, "p", "wait", "", 4)), child)
        self.assertEqual((got["system"], got["overhead"]), (7, 33))

    def test_a_call_inside_another_is_counted_once(self):
        p = process(7, 1, (0, 20, "g", "collect garbage, generation 0", "", None), (5, 10, "s", "close", "", None))
        self.assertEqual([r[2] for rows in p["threads"].values() for r in rows], ["g"])

    def test_the_memory_hooks_look_nothing_up_and_allocate_nothing(self):
        # an allocator calls them with its lock held: a lookup or a string there hung NVIDIA's compiler for good
        text = (HERE.parent / "cuda_calls.cpp").read_text(encoding="utf-8")
        for name in ("mmap", "mmap64", "munmap", "madvise", "mlock", "sched_yield"):
            body = next(r for r in text.splitlines() if f" {name}(" in r and "__THROW" in r)
            self.assertNotIn("REAL", body)
            self.assertIn("memory(", body)
        body = text[text.index("long memory("):]
        body = body[:body.index("\n}\n")]
        for word in ("std::string", "dlsym", "python_line", "static"):
            self.assertNotIn(word, body)

    def test_calls_too_short_to_note_are_added_up_by_name(self):
        p = cuda_timeline.read_calls(f"S\t{AT}\t7\t1\nT\tmmap\t30\t9000\nT\tmmap\t10\t1000", AT + 120_000)
        self.assertEqual(self.summary(p)["short"], [["mmap", 40, 1e-05]])

    def test_only_files_the_program_names_or_imports_are_sent(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            (root / "pkg").mkdir()
            for name, text in (("main.py", "import torch\nfrom pkg import tool\n"), ("pkg/__init__.py", ""), ("pkg/tool.py", "import jaxtyping\n"), ("secret.env", "KEY=1"),
                               ("other.py", "import jax\n"), ("go.sh", "nvcc x.cu -o x\n./x\n"), ("x.cu", "")):
                (root / name).write_text(text)
            command, files, kind, _ = cuda_program.pack(["python3", "main.py", "--steps", "5"], folder=root)
            self.assertEqual((command, kind), (["python", "main.py", "--steps", "5"], "torch"))
            self.assertEqual([str(f.relative_to(root)) for f in files], ["main.py", "pkg/__init__.py", "pkg/tool.py"])
            self.assertEqual([f.name for f in cuda_program.pack(["bash", "go.sh"], folder=root)[1]], ["go.sh", "x.cu"])


if __name__ == "__main__":
    unittest.main()
