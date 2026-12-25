"""Saved timelines: the three formats, and stages with known answers. Run: python3 -m unittest perf/backends/trace/tests/test_trace.py"""
import gzip
import json
import struct
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parents[2]), str(HERE.parent)]
import trace_stages as stages  # noqa: E402
import trace_read as traces  # noqa: E402
import record  # noqa: E402
from trace_read import GAP, WAIT, WORK, Trace  # noqa: E402

HELION = """helion megakernel timeline
kernel mk  rank 0  workers 2  dispatch static
launches 1 kept of 3  globaltimer step 32 ns
times in us from each launch's first worker entry; stamping adds work, so compare times within this timeline

summary: span median 10.00 (min 10.00, max 10.00)
  root  tasks  start  end  (medians over launches)  idle med/max  wait med/max  work med/max  name
  0     2      0.00  8.00  0.00/0.00  0.00/0.00  5.00/8.00  root 0 up projection [lines:3-5]
  1     1      2.00  10.00  0.00/0.00  6.00/6.00  2.00/2.00  root 1 [lines:7-9]

launch 3 1000000000000
worker 0 5 0.000 8.000
worker 1 9 0.000 10.000
task 0 0 0 0.000 0.000 8.000
task 0 1 1 0.000 0.000 2.000
task 1 0 1 2.000 8.000 10.000
"""


def made(lanes, **kw):
    """A trace from {worker: [(stage, seconds, state)]}, each worker alone on its SM."""
    spans = []
    for w, ss in lanes.items():
        t = 0.0
        for name, d, state in ss:
            spans.append((w, name, t, t + d, state))
            t += d
    return Trace("Test", "k", {w: f"SM {i}" for i, w in enumerate(lanes)}, spans, **kw)


def explained(trace):
    with tempfile.NamedTemporaryFile() as f:
        rec = stages.explain(trace, f.name)
    return rec, {r["name"]: r for r in rec["stages"]}


def causes(rec):
    return {c["id"]: round(c["share"], 3) for c in rec["causes"]}


def mkprof(entries, marks, procs=2, slots=1, wide=4):
    conf = {"instruction_types": {"8": {"name": "Up Matmul"}}, "event_types": marks, "num_gpus": 1, "total_processors": procs, "max_instructions": slots,
            "instruction_format": {"instruction_length": wide, "timing_length": 128},
            "functional_units": {"0": {"name": "Loader", "event_range": {"start": 16, "end": 47}, "special_events": {"start": 8, "end": 9}}}}
    head = b"MKPROF1.2\n" + json.dumps(conf).encode()
    head += b"\0" * (-len(head) % 4)
    n = procs * slots
    ops, stamps = [0] * n * wide, [0] * n * 128
    for i, (op, events) in entries.items():
        ops[i * wide] = op
        for k, v in events.items():
            stamps[i * 128 + k] = v
    return head + struct.pack(f"<{n * wide}i", *ops) + bytes(8 * n) + struct.pack(f"<{n * 128}I", *stamps)


RIGHT = {"5": {"name": "STORE_EVENT"}, "7": {"name": "WAIT_EVENT"}, "8": {"name": "READY_EVENT"}}
DEFAULT = {"5": {"name": "WAIT_EVENT"}, "6": {"name": "READY_EVENT"}, "7": {"name": "ERROR_EVENT"}}


class Formats(unittest.TestCase):
    def test_helion(self):
        t = traces.helion(HELION)
        self.assertEqual(t.workers, {"worker 0": "SM 5", "worker 1": "SM 9"})
        rec, rows = explained(t)
        self.assertEqual(record.problems(rec), [])
        self.assertAlmostEqual(rec["metric"]["value"], 0.010)
        self.assertEqual(causes(rec), {"sync": 0.3, "imbalance": 0.1})
        self.assertAlmostEqual(rows["root 1 [lines:7-9]"]["share"], 0.4)
        self.assertAlmostEqual(rows["root 1 [lines:7-9]"]["causes"][0]["share"], 0.75)
        # worker 1 waited for worker 0's 8 us, so halving that stage ends the launch at 6 us
        self.assertAlmostEqual(rows["root 0 up projection [lines:3-5]"]["saves"]["high"], 0.4)

    def test_a_real_intra_kernel_profiler_trace_matches_that_tools_own_summary(self):
        doc = json.loads(gzip.decompress((HERE / "ikp_gemm_part.json.gz").read_bytes()))
        t = traces.ikp(doc, doc["part_of_summary"])
        self.assertFalse(t.complete)
        rec, rows = explained(t)
        self.assertEqual(record.problems(rec), [])
        self.assertEqual({n: r["parent"] for n, r in rows.items()}, {"total": None, "compute": "total", "load_A": "total", "load_B": "total", "store": "total"})
        for r in doc["part_of_summary"]["regions"]:         # a stage's time over the four warps is that tool's count times its mean
            took = sum(e["dur"] for e in doc["traceEvents"] if e["name"] == r["name"]) * 1e-9
            self.assertAlmostEqual(rows[r["name"]]["share"] * t.length * 4, took, places=9)
        self.assertTrue(all(r["saves"] is None for r in rows.values()))     # 4 of 1024 blocks can't say
        self.assertEqual(rec["unexplained"], 1)

    def test_any_chrome_trace(self):
        ev = [{"ph": "M", "name": "process_name", "pid": 1, "args": {"name": "TPU:0"}}, {"ph": "M", "name": "thread_name", "pid": 1, "tid": 7, "args": {"name": "ops"}},
              {"ph": "X", "name": "fusion", "pid": 1, "tid": 7, "ts": 100, "dur": 600}, {"ph": "B", "name": "wait for infeed", "pid": 1, "tid": 7, "ts": 700},
              {"ph": "E", "pid": 1, "tid": 7, "ts": 1100}, {"ph": "X", "name": "fusion", "pid": 1, "tid": 8, "ts": 100, "dur": 1000}, {"ph": "C", "name": "mem", "pid": 1, "ts": 5}]
        with tempfile.NamedTemporaryFile(suffix=".json.gz") as f:
            f.write(gzip.compress(json.dumps({"traceEvents": ev, "deviceProperties": [{"name": "Chip 9"}]}).encode()))
            f.flush()
            rec = stages.explain(traces.read(f.name), f.name)
        self.assertEqual(record.problems(rec), [])
        self.assertEqual(([u["id"] for u in rec["units"]], rec["target"]["name"]), (["TPU:0 / ops", "TPU:0 / thread 8"], "Chip 9"))
        self.assertEqual(causes(rec), {"sync": 0.2})
        self.assertAlmostEqual(rec["metric"]["value"], 1)

    def test_mkprof_waits_follow_the_kernels_numbers(self):
        events = {8: 1600, 9: 9600, 16: 1600 | 7, 17: 5600 | 8, 18: 7600 | 5}
        for marks in (RIGHT, DEFAULT):
            t = traces.mkprof(mkprof({0: (8, events), 1: (8, {8: 1600, 9: 9600})}, marks))
            self.assertEqual([(s[0], round(s[3] * 1e9)) for s in t.spans if s[4] == WAIT], [("SM 0 loader", 4000)])
            rec, rows = explained(t)
            self.assertEqual(record.problems(rec), [])
            self.assertEqual(causes(rec), {"sync": 0.25})
            self.assertIsNone(rows["Up Matmul"]["saves"])                    # its SMs can't be lined up

    def test_mkprof_that_wraps_is_said(self):
        t = traces.mkprof(mkprof({0: (8, {8: 1600, 9: 9600}), 1: (8, {8: 9600, 9: 1600})}, RIGHT))
        self.assertTrue(any("wrap" in c for c in t.caveats))

    def test_asynchronous_spans_links_and_repeats(self):
        rows = [{"ph": "X", "name": f"turn #{i}", "pid": 1, "tid": 1, "ts": i * 10, "dur": 10} for i in range(4)]
        for i, (a, b) in enumerate(((0, 15), (5, 20), (20, 40))):          # the first two overlap, so they need two rows
            rows += [{"ph": "b", "cat": "io", "id": i, "name": "fetch", "pid": 1, "tid": 1, "ts": a}, {"ph": "e", "cat": "io", "id": i, "name": "fetch", "pid": 1, "tid": 1, "ts": b}]
        rows += [{"ph": "s", "id": 1, "name": "x", "cat": "x", "pid": 1, "tid": 1, "ts": 1}, {"ph": "C", "name": "queue", "pid": 1, "tid": 1, "ts": 1, "args": {"n": 1}}]
        t = traces.chrome({"traceEvents": rows})
        self.assertEqual(sorted((w.split(" / ")[1], round(a * 1e6), round(b * 1e6)) for w, n, a, b, _ in t.spans if n == "fetch"), [("asynchronous fetch", 0, 15), ("asynchronous fetch", 20, 40), ("asynchronous fetch 2", 5, 20)])
        self.assertEqual({n for _, n, *_ in t.spans}, {"turn", "fetch"})
        self.assertTrue(any("1 links" in c for c in t.caveats) and any("queue" in c for c in t.caveats))

    def test_damaged_and_foreign_files_are_refused_in_words(self):
        good = mkprof({0: (8, {8: 1600, 9: 9600})}, RIGHT)
        for data in (good[:-4], b"MKPROF1.1\n{}", b"MKPROF1.2\nnope", b'{"traceEvents": [{"ph": "X", "name": "a", "ts": "x", "dur": 1}]}', b"\x1f\x8bnope",
                     b'{"traceEvents": []}', b"int main() {}", b"", HELION.replace("task 1 0 1 2.000", "task 1 0 1 x").encode(), HELION[:120].encode()):
            with tempfile.NamedTemporaryFile() as f:
                f.write(data)
                f.flush()
                with self.assertRaises(traces.NotATrace, msg=data[:40]):
                    traces.read(f.name)


class Stages(unittest.TestCase):
    def test_a_replay_that_changes_nothing_gives_the_same_length(self):
        for t in (traces.helion(HELION), self.barrier(), self.straggler()):
            for wide in (False, True):
                self.assertAlmostEqual(stages.replay(t, stages.segments(t), None, 1, wide), t.length)

    def barrier(self):
        """Four SMs: `a` takes 2, 4, 6 and 8, all wait for the slowest, then `b` takes 2."""
        return made({i: [("a", 2 * i, WORK), ("sync", 8 - 2 * i, WAIT), ("b", 2, WORK)] if i < 4 else [("a", 8, WORK), ("b", 2, WORK)] for i in (1, 2, 3, 4)})

    def straggler(self):
        return made({i: [("a", 4, WORK), ("b", 6 if i == 3 else 1, WORK)] for i in range(4)})

    def test_barrier(self):
        rec, rows = explained(self.barrier())
        self.assertEqual(causes(rec), {"sync": 0.3})
        # halving `a` everywhere takes 4 of the 10; halving `b` takes 1
        self.assertAlmostEqual(rows["a"]["saves"]["low"], 0.4)
        self.assertAlmostEqual(rows["b"]["saves"]["high"], 0.1)
        self.assertIn("making a twice as fast", rec["answer"])

    def test_straggler(self):
        rec, rows = explained(self.straggler())
        self.assertEqual(causes(rec), {"imbalance": 0.375})
        self.assertIn("SM 3 finished 50% of the run after the middle SM, with the most extra time in b", rec["answer"])
        # `a` has the most time, but only the straggler's `b` holds up the end more
        self.assertGreater(rows["a"]["share"], rows["b"]["share"])
        self.assertGreater(rows["b"]["saves"]["high"], rows["a"]["saves"]["high"])

    def test_a_tail_left_by_a_late_start_is_the_starts(self):
        t = Trace("Test", "k", {0: "SM 0", 1: "SM 1"}, [(0, "a", 0, 4, WORK), (1, "a", 3, 10, WORK)])
        rec, _ = explained(t)       # SM 1 began 3 late and SM 0 waits 6 at the end: 3 of those for the late start, 3 for the longer work
        self.assertEqual(causes(rec), {"launch": 0.3, "imbalance": 0.15})

    def test_healthy(self):
        rec, _ = explained(made({i: [("a", 4, WORK), ("b", 4, WORK)] for i in range(4)}))
        self.assertEqual((causes(rec), rec["advice"]), ({}, []))

    def test_nested_stages_count_once_and_work_hides_a_wait_on_the_same_sm(self):
        t = Trace("Test", "k", {"x": "SM 0", "y": "SM 0"}, [("x", "all", 0, 10, WORK), ("x", "in", 2, 5, WORK), ("y", "w", 0, 10, WAIT)])
        rec, rows = explained(t)
        self.assertEqual((rows["all"]["share"], rows["in"]["share"], rows["in"]["parent"]), (1, 0.3, "all"))
        self.assertEqual(causes(rec), {})

    def test_a_worker_that_takes_over_an_sm_moves_with_the_one_before(self):
        t = Trace("Test", "k", {"x": "SM 0", "y": "SM 0"}, [("x", "a", 0, 6, WORK), ("y", "b", 6, 10, WORK)])
        _, rows = explained(t)
        self.assertAlmostEqual(rows["a"]["saves"]["low"], 0.3)

    def test_a_name_used_inside_two_stages_is_two_stages(self):
        t = made({0: [("x", 4, WORK), ("y", 4, WORK)]})
        t = Trace("Test", "k", t.workers, t.spans + [(0, "load", 1, 2, WORK), (0, "load", 5, 7, WORK)])
        rec, rows = explained(t)
        self.assertEqual(record.problems(rec), [])
        self.assertEqual({n: (r["share"], r["parent"]) for n, r in rows.items() if "load" in n}, {"x > load": (0.125, "x"), "y > load": (0.25, "y")})
        self.assertAlmostEqual(rows["y"]["saves"]["low"], 0.25)

    def test_every_moment_is_counted_once(self):
        t = Trace("Test", "k", {"x": "SM 0", "y": "SM 0", "z": "SM 1"},
                  [("x", "", 1, 9, GAP), ("x", "a", 2, 4, WORK), ("x", "a", 2, 3, WAIT), ("y", "b", 3, 8, WORK), ("z", "b", 0, 2, WORK), ("z", "c", 5, 10, WAIT)])
        for got in stages.per_place(t, stages.segments(t)).values():
            self.assertAlmostEqual(sum(got.values()), t.length)
        self.assertEqual(record.problems(explained(t)[0]), [])


class Planted(unittest.TestCase):
    def test_the_planted_files_are_what_their_maker_writes(self):
        sys.path.insert(0, str(HERE.parent / "planted"))
        import make
        for name, text in make.files().items():
            self.assertEqual((HERE.parent / "planted" / name).read_text(), text, name)


if __name__ == "__main__":
    unittest.main()
