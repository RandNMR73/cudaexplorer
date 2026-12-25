"""Counter files of Nsight Compute and rocprof: python3 perf/backends/trace/tests/test_counters.py

The files are made up by planted/counter_make.py, in the layout those tools write; planted/counter_answers.json was written first.
"""
import json
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
PLANTED = HERE.parent / "planted"
sys.path[:0] = [str(HERE.parent), str(HERE.parents[2]), str(PLANTED)]
import backends  # noqa: E402
import counter_make  # noqa: E402
import ml_counters  # noqa: E402
import record  # noqa: E402

ANSWERS = json.loads((PLANTED / "counter_answers.json").read_text())


def why(path):
    return backends.why(backends.Request(path=Path(path)), "trace")


class Planted(unittest.TestCase):
    def test_the_files_are_what_their_maker_writes(self):
        for name, text in counter_make.files().items():
            self.assertEqual((PLANTED / name).read_text(), text, name)

    def test_every_answer_written_down_first_is_found(self):
        for name, want in ANSWERS.items():
            if name == "about":
                continue
            with self.subTest(name):
                rec = why(PLANTED / name)
                got = {c["id"]: c["share"] for c in rec["causes"]}
                self.assertEqual(got.keys(), want["causes"].keys())
                for c, v in want["causes"].items():
                    self.assertAlmostEqual(got[c], v, places=4, msg=c)
                self.assertAlmostEqual(rec["unexplained"], want["unexplained"], places=4)
                if want["main"]:
                    self.assertEqual(record.main_cause(rec), want["main"])
                if want["seconds"]:
                    self.assertAlmostEqual(rec["metric"]["value"], want["seconds"] * 1e3)
                numbers = {(c["of"], c["name"]): c for c in rec["counters"]}
                for kernel, n, v, unit in want["counters"]:
                    self.assertAlmostEqual(numbers[kernel, n]["value"] / v, 1, places=6, msg=n)
                    self.assertEqual(numbers[kernel, n]["unit"], unit)
                    self.assertTrue(numbers[kernel, n]["said"])
                if "lines" in want:
                    self.assertEqual([(r["file"], r["line"], round(r["share"], 6)) for r in rec["lines"]], [tuple(x) for x in want["lines"]])
                self.assertNotIn("/home/ann", json.dumps(rec))


class Reading(unittest.TestCase):
    def test_a_counter_file_needs_no_hardware_named_and_other_tables_stay_where_they_were(self):
        for name in counter_make.files():
            self.assertEqual(backends.for_file(PLANTED / name), ["trace"], name)
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "ops_perf_results.csv"
            f.write_text("OP CODE,OP TYPE,GLOBAL CALL COUNT,DEVICE ID,ATTRIBUTES\nMatmul,tt_dnn_device,1,0,x\n")
            self.assertEqual(backends.for_file(f), ["tt"])

    def test_a_real_file_of_rocprofv3(self):
        rec = why(HERE.parents[1] / "amd" / "tests" / "saved" / "vectors_counter_collection.csv")
        self.assertTrue(rec["counters"])
        self.assertEqual(rec["metric"]["unit"], "ms")

    def test_the_amd_readers_files_are_sent_there(self):
        for f in sorted((HERE.parents[1] / "amd" / "tests" / "saved").glob("*pc_sampling*.csv")):
            with self.assertRaisesRegex(Exception, "--on amd"):
                why(f)

    def test_numbers_as_people_write_them(self):
        n = ml_counters.number
        self.assertEqual([n("868,727,598.57"), n("0.31"), n("1,024"), n(""), n("abc"), n("nan")], [868727598.57, 0.31, 1024, None, None, None])
        self.assertEqual([n("868.727.598,57", True), n("0,31", True), n("12.5", True)], [868727598.57, 0.31, 12.5])
        self.assertTrue(ml_counters.decimals(["1", "0,31"]))
        self.assertFalse(ml_counters.decimals(["1,024", "868,727,598.57", "a,b"]))

    def test_units(self):
        self.assertEqual(ml_counters.base(13.13, "Gbyte/s"), (13.13e9, "B/s"))
        self.assertEqual(ml_counters.base(2, "msecond")[1], "s")
        self.assertEqual(ml_counters.base(5, "%"), (5, "%"))

    def test_a_table_without_what_it_takes_explains_nothing_and_says_so(self):
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "x.csv"
            f.write_text(counter_make.raw("k(int)", [("gpu__time_duration.sum", "ns", "1000"), ("l1tex__t_sector_hit_rate.pct", "%", "50")]))
            rec = why(f)
        self.assertEqual((rec["causes"], rec["unexplained"]), ([], 1.0))
        self.assertTrue(any("One or More Eligible" in c for c in rec["caveats"]))

    def of(self, text):
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "x.csv"
            f.write_text(text)
            return why(f)

    BASE = [("GPU Speed Of Light Throughput", "Elapsed Cycles", "cycle", "1000"), ("GPU Speed Of Light Throughput", "SM Active Cycles", "cycle", "1000"), ("GPU Speed Of Light Throughput", "Duration", "nsecond", "1000"), ("Scheduler Statistics", "One or More Eligible", "%", "20")]

    def test_the_largest_stall_from_nsights_own_sentence(self):
        rule = [("WarpStateStats", "CPIStall", "On average, each warp of this kernel spends 30.0 cycles being stalled waiting for the L1 instruction queue for local and global (LG) memory operations to be not full. More.", "global", "1.1")]
        rec = self.of(counter_make.details("k(int)", self.BASE + [("Warp State Statistics", "Warp Cycles Per Issued Instruction", "cycle", "40")], rule))
        self.assertAlmostEqual({c["id"]: c["share"] for c in rec["causes"]}["memory"], 0.8 * 30 / 40)
        self.assertAlmostEqual(rec["unexplained"], 0.2)

    def test_a_hit_rate_that_may_be_a_fraction_is_left_out(self):
        rec = self.of(counter_make.details("k(int)", self.BASE + [("Memory Workload Analysis", "L2 Hit Rate", "%", "0.96")]))
        self.assertFalse([c for c in rec["counters"] if "hit rate" in c["name"]])
        self.assertTrue(any("2021" in c for c in rec["caveats"]))

    def test_shares_of_samples_promise_no_time(self):
        self.assertFalse([a for a in why(PLANTED / "nsight_source.csv")["advice"] if "at_most" in a])

    def test_more_than_half_unexplained_is_the_first_sentence(self):
        for name in ANSWERS:
            if name != "about":
                rec = why(PLANTED / name)
                self.assertEqual("is unexplained" in rec["answer"].split(". ")[0], rec["unexplained"] > 0.5, name)
        self.assertTrue(why(PLANTED / "rocprof_counters.csv")["answer"].startswith("75% of the kernels' time is unexplained. "))
        self.assertFalse(record.untried_in(why(PLANTED / "nsight_full.csv")["caveats"]))

    def test_a_timeline_is_offered_only_for_files_that_have_one(self):
        """A table of counters has no times, so the command for the timeline would only fail on it."""
        import closeups
        for name, views in (("nsight_full.csv", 0), ("nsys_host.sqlite", 1), ("torch_loader.json.gz", 1)):
            kept = {"record": why(PLANTED / name), "request": {"file": str(PLANTED / name)}}
            cause = max(kept["record"]["causes"], key=lambda c: c["share"])["id"]
            self.assertLessEqual(len(closeups.closer(kept, cause, [])), views, name)
            if cause in closeups.views()["timeline/run"]["causes"]:
                self.assertEqual(len(closeups.closer(kept, cause, [])), views, name)

    def test_long_names_that_look_alike_stay_apart(self):
        head = "Dispatch_ID,Kernel_Name,SQ_WAVES,Start_Timestamp,End_Timestamp\n"
        rec = self.of(head + "".join(f'{i},"void f<{"x" * 200}{i}>(int)",5,{i}0,{i}9\n' for i in range(1, 4)))
        self.assertEqual(sorted(s["name"] for s in rec["stages"]), ["f", "f (2)", "f (3)"])

    def test_damaged_tables_are_refused_in_words(self):
        with tempfile.TemporaryDirectory() as d:
            for text in ("Counter_Name,Counter_Value\nSQ_WAVES,1\n", '"ID","Process ID","Process Name","Host Name","Kernel Name","Section Name","Metric Name"\n'):
                f = Path(d) / "x.csv"
                f.write_text(text)
                with self.assertRaises(Exception) as err:
                    why(f)
                self.assertNotIsInstance(err.exception, (KeyError, IndexError, ZeroDivisionError, AttributeError))


if __name__ == "__main__":
    unittest.main()
