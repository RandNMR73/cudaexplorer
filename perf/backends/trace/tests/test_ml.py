"""Recordings of machine learning programs: python3 perf/backends/trace/tests/test_ml.py

The files are made up by planted/ml_make.py, with the answers written down first in planted/ml_answers.json. They test the reading and the reasoning, not a machine.
"""
import gzip
import json
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
PLANTED = HERE.parent / "planted"
sys.path[:0] = [str(HERE.parent), str(HERE.parents[2]), str(PLANTED)]
import backends  # noqa: E402
import ml_account  # noqa: E402
import ml_explain  # noqa: E402
import ml_make  # noqa: E402
import ml_run  # noqa: E402
import ml_torch  # noqa: E402
import record  # noqa: E402

ANSWERS = json.loads((PLANTED / "ml_answers.json").read_text())


def why(path):
    return backends.why(backends.Request(path=Path(path)), "trace")


def of(doc, name="t.json"):
    """The record of a trace document or a list of events."""
    with tempfile.TemporaryDirectory() as d:
        f = Path(d) / name
        f.write_text(json.dumps(doc if isinstance(doc, dict) else {"schemaVersion": 1, "traceEvents": doc}))
        return why(f)


def causes(rec):
    return {c["id"]: c["share"] for c in rec["causes"]}


class Planted(unittest.TestCase):
    def test_the_files_are_what_their_maker_writes(self):
        for name, text in ml_make.files().items():
            self.assertEqual(gzip.decompress((PLANTED / name).read_bytes()).decode(), text, name)

    def test_every_answer_written_down_first_is_found(self):
        for name, want in ANSWERS.items():
            if name == "about":
                continue
            with self.subTest(name):
                rec = why(PLANTED / name)
                s = ml_explain.Sums(ml_torch.read(ml_torch.parse(gzip.decompress((PLANTED / name).read_bytes()))))
                near = 0.0012           # the last kernel can end just after the last step
                self.assertAlmostEqual(rec["metric"]["value"], want["step_ms"], places=3)
                self.assertEqual((rec["metric"]["samples"], len(rec["steps"])), (want["steps"], want["steps"]))
                self.assertAlmostEqual(s.states["kernel"], want["compute"], delta=near)
                self.assertAlmostEqual(s.states["talk"], want["talk_alone"], delta=near)
                self.assertAlmostEqual(s.states["copy"], want["copy_alone"], delta=near)
                idle = {}
                for who, v in s.idle.items():
                    idle[who.cause or "unexplained"] = idle.get(who.cause or "unexplained", 0) + v
                for cause in idle.keys() | want.get("idle", {}).keys():
                    self.assertAlmostEqual(idle.get(cause, 0), want.get("idle", {}).get(cause, 0), delta=near, msg=cause)
                if "overlap" in want:
                    self.assertAlmostEqual(s.overlap, want["overlap"], delta=near)
                self.assertEqual(record.main_cause(rec), want["main"])
                if want["main"]:
                    first = rec["advice"][0]
                    self.assertEqual(first["cause"], want["main"])
                    self.assertIn(want["first"].lower(), (first["try"] + first["why"]).lower())
                if "reads_back_per_step" in want:
                    self.assertIn(f"{want['reads_back_per_step']} times a step", rec["advice"][0]["why"])

    def test_more_than_half_unexplained_is_the_first_sentence(self):
        for name in ANSWERS:
            if name.endswith(".gz"):
                rec = why(PLANTED / name)
                self.assertEqual("is unexplained" in rec["answer"].split(". ")[0], rec["unexplained"] > 0.5, name)
        self.assertTrue(why(PLANTED / "torch_full.json.gz")["answer"].startswith("100% of the time is unexplained. "))
        without = of([x("cpu_op", "aten::mm", 0, 90), x("cpu_op", "aten::add", 100, 50)])                 # PyTorch, and no GPU
        self.assertGreater(without["unexplained"], 0.5)
        self.assertIn("is unexplained", without["answer"].split(". ")[0])

    def test_what_a_name_says_is_worked_out_once(self):
        """Asked again for every event, this took most of the time on a real trace."""
        many = [x("python_function", f"job.py({i % 3}): f{i % 3}", i * 10, 5) for i in range(3000)] + started("k", (30010, 5), 30020, 5, 1)
        ml_account.loads_data.cache_clear()
        of(many)
        self.assertLess(ml_account.loads_data.cache_info().misses, 20)

    def test_the_time_adds_up(self):
        for name in ANSWERS:
            if name != "about":
                rec = why(PLANTED / name)
                self.assertAlmostEqual(sum(r["share"] for r in rec["device_time"]), 1, places=6)
                self.assertAlmostEqual(sum(causes(rec).values()) + rec["unexplained"], 1, places=6)

    def test_the_fix_saves_no_more_than_was_said(self):
        """The fixed file is the same program without the planted fault. Its step can't be shorter than the most that was promised."""
        for name, want in ANSWERS.items():
            if name == "about" or not want["main"]:
                continue
            with self.subTest(name):
                rec, fixed = why(PLANTED / name), why(PLANTED / name.replace(".json", "_fixed.json"))
                saved = 1 - fixed["metric"]["value"] / rec["metric"]["value"]
                self.assertGreater(saved, 0.1)
                self.assertLessEqual(saved, rec["advice"][0]["at_most"] + 0.002)


class Chain(unittest.TestCase):
    def test_it_covers_the_run_once(self):
        for name in ANSWERS:
            if name == "about":
                continue
            run = ml_torch.read(ml_torch.parse(gzip.decompress((PLANTED / name).read_bytes())))
            got = ml_account.chain(run, ml_account.Host(run))
            self.assertEqual((got[0][0], got[-1][1]), (run.begin, run.end))
            for x, y in zip(got, got[1:]):
                self.assertEqual(x[1], y[0])


def x(cat, name, a, dur, tid=1, pid=9, **args):
    """One event, in microseconds."""
    return {"ph": "X", "cat": cat, "name": name, "pid": pid, "tid": tid, "ts": a, "dur": dur, "args": args}


def started(name, call, at, dur, link, stream=7, tid=1, cat="kernel", device=0, **args):
    """A call and the work it started."""
    return [x("cuda_runtime", "cudaLaunchKernel", *call, tid=tid, correlation=link), x(cat, name, at, dur, tid=stream, pid=device, device=device, stream=stream, correlation=link, **args)]


class Cases(unittest.TestCase):
    """Each file is a few events, and each answer was worked out by hand."""

    def test_work_that_was_queued_and_did_not_begin_has_no_cause(self):
        # both started by 20; the GPU does nothing from 120 to 220. 10 of it is a normal gap, and nothing says what the other 90 are
        rec = of([*started("a", (0, 10), 20, 100, 1), *started("b", (10, 10), 220, 80, 2)])
        self.assertAlmostEqual(causes(rec)["launch"], (20 + 10) / 300)
        rows = {r["name"]: r["share"] for r in rec["device_time"]}
        self.assertAlmostEqual(rows["idle with work in the queue"], 90 / 300)
        self.assertAlmostEqual(rec["unexplained"], 270 / 300)

    def test_a_kernel_told_to_wait_for_a_copy_on_another_stream(self):
        rows = [*started("Memcpy HtoD (Pinned -> Device)", (0, 10), 10, 200, 1, stream=20, cat="gpu_memcpy", bytes=100), *started("first", (10, 10), 20, 30, 2), *started("second", (30, 10), 210, 90, 4),
                x("cuda_sync", "Stream Wait Event", 25, 1, tid=7, pid=0, stream=7, device=0, correlation=3, wait_on_stream=20, wait_on_cuda_event_record_corr_id=2)]
        rec = of(rows)
        self.assertAlmostEqual(causes(rec)["transfer"], (10 + 160) / 300)
        run = ml_torch.read({"traceEvents": rows})
        got = [w.name for _, _, w, _ in ml_account.chain(run, ml_account.Host(run)) if isinstance(w, ml_run.Work)]
        self.assertEqual(got, ["Memcpy HtoD (Pinned -> Device)", "second"])

    def test_work_without_its_call_is_said_and_not_guessed(self):
        rec = of([*started("a", (0, 10), 10, 90, 1), x("kernel", "b", 200, 100, tid=7, pid=0, device=0, stream=7, correlation=99)])
        self.assertAlmostEqual({r["name"]: r["share"] for r in rec["device_time"]}["idle, no link to a call"], 100 / 300)
        self.assertTrue(any("1 of 2 pieces of GPU work have no call" in c for c in rec["caveats"]))

    def test_the_recorders_own_time_is_its_own(self):
        rec = of([*started("a", (0, 10), 10, 90, 1), x("overhead", "Buffer Flush", 120, 50, tid=0, pid=-1), *started("b", (190, 10), 200, 100, 2)])
        parts = {p["name"]: p["share"] for c in rec["causes"] for p in c["parts"]}
        self.assertAlmostEqual(parts[record.OURS], 50 / 300)

    def test_names_from_2022(self):
        def old(cat, new):
            return {**new, "cat": cat}
        launch, kernel = started("a", (0, 10), 10, 90, 1)
        rec = of([old("Runtime", launch), old("Kernel", kernel), *(old(c, e) for c, e in zip(("Runtime", "Memcpy"), started("Memcpy DtoH (Device -> Pageable)", (100, 10), 110, 90, 2)))])
        self.assertAlmostEqual(causes(rec)["transfer"], 90 / 200)

    def test_two_gpus_are_averaged(self):
        rec = of([*started("a", (0, 10), 10, 190, 1), *started("b", (0, 10), 10, 90, 2, device=1, tid=2)])
        self.assertAlmostEqual({r["name"]: r["share"] for r in rec["device_time"]}["running kernels"], (190 + 90) / 400)
        self.assertEqual([u["id"] for u in rec["units"] if u["kind"] == "GPU"], ["GPU 0", "GPU 1"])

    def test_which_step_was_slow_and_why(self):
        rows = []
        for i, late in enumerate((0, 0, 300, 0)):
            a = i * 200 + (300 if i > 2 else 0)
            rows += [x("user_annotation", f"ProfilerStep#{i}", a, 200 + late), x("cpu_op", "aten::add", a, 100 + late), *started("k", (a + 90 + late, 10), a + 100 + late, 100, i + 1)]
        self.assertIn("Step 2 took 500 us and the usual one 200 us: the GPU waited longer for the host (the framework's operators), by 300 us", of(rows)["answer"])

    def test_memory_and_counters_over_time(self):
        rows = [*started("a", (0, 10), 10, 90, 1), {"ph": "C", "name": "power", "pid": 0, "tid": 0, "ts": 50, "args": {"W": 70.5}}]
        rows += [{"ph": "i", "s": "t", "cat": "cpu_instant_event", "name": "[memory]", "pid": 9, "tid": 1, "ts": t, "args": {"Device Type": 1, "Device Id": 0, "Total Allocated": n, "Total Reserved": 4096}} for t, n in ((5, 1024), (20, 3072), (30, 2048))]
        got = {r["name"]: r for r in of(rows)["series"]}
        self.assertEqual((got["GPU 0 memory in tensors"]["most"], got["GPU 0 memory PyTorch keeps"]["least"]), (3072, 4096))
        self.assertEqual(got["0 power W"]["mean"], 70.5)

    def test_a_collective_keeps_what_joins_it_to_other_ranks(self):
        run = ml_torch.read(ml_torch.parse(gzip.decompress((PLANTED / "torch_comm.json.gz").read_bytes())))
        t = run.talks[1]
        self.assertEqual({k: t[k] for k in ("op", "group", "ranks", "peer", "seq", "bytes", "size")}, {"op": "all_reduce", "group": "0", "ranks": (0, 1, 2, 3), "peer": None, "seq": 2, "bytes": 100_000_000, "size": 4})
        self.assertEqual((t["end"] - t["start"], t["launch"] - run.steps[1][2]), (70_000_000, 50_000))
        rec = why(PLANTED / "torch_comm.json.gz")
        self.assertEqual({k: rec["part"][k] for k in ("rank", "world", "device", "process", "clock")},
                         {"rank": 1, "world": 4, "device": "cuda:0", "process": 4242, "clock": {"kind": "unix", "zero": 1700000000000000000}})

    def test_a_time_since_1970_keeps_its_nanoseconds(self):
        text = json.dumps({"traceEvents": started("a", (0, 10), 0, 5, 1)}).replace('"ts": 0', '"ts": 1712195495505583.123')
        self.assertEqual(ml_torch.read(ml_torch.parse(text.encode())).zero, 1712195495505583123)

    def test_labels_and_steps(self):
        rec = why(PLANTED / "torch_loader.json.gz")
        got = {r["name"]: r for r in rec["labels"]}
        self.assertEqual((got["ProfilerStep"]["count"], got["ProfilerStep"]["time"]["max"]), (5, 100_000_000))
        self.assertEqual([s["step"] for s in rec["steps"]], [10, 11, 12, 13, 14])

    def test_damaged_files_are_refused_in_words(self):
        good = json.dumps({"traceEvents": started("a", (0, 10), 10, 90, 1)})
        for bad in (good[:-20], good.replace('"ts": 0', '"ts": "x"'), good.replace('"ts": 0', '"ts": NaN'), good.replace('"dur": 90', '"dur": []')):
            with tempfile.TemporaryDirectory() as d, self.assertRaises(Exception) as err:
                f = Path(d) / "t.json"
                f.write_text(bad)
                why(f)
            self.assertIn("t.json", str(err.exception), bad[:60])

    def test_folders_stay_out_of_the_answer(self):
        rows = [x("python_function", "/home/ann/proj/train.py(4): go", 0, 400), x("python_function", "/home/ann/env/site-packages/torch/nn/modules/module.py(9): call", 20, 200),
                *started("k", (10, 10), 20, 90, 1), *started("k", (300, 10), 310, 90, 2)]
        rec = of(rows)
        self.assertEqual([(r["file"], r["line"]) for r in rec["lines"]], [("train.py", 4)])
        self.assertNotIn("/home/ann", json.dumps(rec))
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "t.json"
            f.write_text(json.dumps({"traceEvents": rows}))
            import trace_read
            self.assertFalse([n for _, n, *_ in trace_read.read(f).spans if "/home/ann" in n])

    def test_a_file_that_python_cannot_unpack_says_what_to_run(self):
        with tempfile.TemporaryDirectory() as d, self.assertRaisesRegex(Exception, "zstd -d t.json.zst"):
            f = Path(d) / "t.json.zst"
            f.write_bytes(b"\x28\xb5\x2f\xfd1234")
            why(f)

    def test_a_kernels_name_in_short(self):
        for long, want in (("void at::native::vectorized_elementwise_kernel<4, at::native::FillFunctor<int>, at::detail::Array<char*, 1> >(int, at::native::FillFunctor<int>)", "vectorized_elementwise_kernel"),
                           ("void (anonymous namespace)::softmax<float>(float) [clone .1]", "softmax"), ("ncclKernel_AllReduce_RING_LL_Sum_float(ncclWorkElem)", "ncclKernel_AllReduce_RING_LL_Sum_float"),
                           ("Cijk_Alik_Bljk_SB.kd", "Cijk_Alik_Bljk_SB"), ("conv2d", "conv2d")):
            self.assertEqual(ml_run.short(long), want)


class Page(unittest.TestCase):
    def test_the_timeline_follows_the_links(self):
        sys.path.insert(0, str(HERE.parents[3] / "timeline"))
        import timeline_view
        for name in ANSWERS:
            if name == "about":
                continue
            v = timeline_view.open_file(PLANTED / name)
            self.assertAlmostEqual(v.chain[0]["start"], 0, places=9)
            self.assertAlmostEqual(v.chain[-1]["end"], v.trace.length, places=9)
            for p, q in zip(v.chain, v.chain[1:]):
                self.assertAlmostEqual(p["end"], q["start"], places=9)
            self.assertEqual(v.page()["answer"], why(PLANTED / name)["answer"])


if __name__ == "__main__":
    unittest.main()
