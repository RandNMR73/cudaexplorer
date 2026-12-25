"""Nsight Systems' SQLite export: python3 perf/backends/trace/tests/test_nsys.py

The files are made up by planted/nsys_make.py after the documented schema (v2026.6); planted/nsys_answers.json was written first. No real export was read.
"""
import json
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
PLANTED = HERE.parent / "planted"
sys.path[:0] = [str(HERE.parent), str(HERE.parents[2]), str(PLANTED)]
import backends  # noqa: E402
import ml_explain  # noqa: E402
import ml_nsys  # noqa: E402
import nsys_make  # noqa: E402
import record  # noqa: E402

ANSWERS = json.loads((PLANTED / "nsys_answers.json").read_text())


def why(path):
    return backends.why(backends.Request(path=Path(path)), "trace")


class Planted(unittest.TestCase):
    def test_the_files_are_what_their_maker_writes(self):
        for name, make in nsys_make.files().items():
            kept = sqlite3.connect(PLANTED / name)
            self.assertEqual(list(kept.iterdump()), list(make().db.iterdump()), name)
            kept.close()

    def test_every_answer_written_down_first_is_found(self):
        for name, want in ANSWERS.items():
            if name == "about":
                continue
            with self.subTest(name):
                rec, s = why(PLANTED / name), ml_explain.Sums(ml_nsys.read(PLANTED / name))
                # `main` was written down as the costliest cause. The shared rule names a main cause only when it outweighs all that is unexplained, and the time in kernels is: it names none for nsys_host and nsys_two.
                self.assertEqual(max(rec["causes"], key=lambda c: c["share"])["id"], want["main"])
                self.assertEqual(record.main_cause(rec), want["main"] if name == "nsys_copy.sqlite" else None)
                self.assertAlmostEqual(rec["metric"]["value"], want["step_ms"], places=3)
                self.assertEqual(len(rec["steps"]), want["steps"])
                self.assertAlmostEqual(s.states["kernel"], want["compute"], places=4)
                self.assertAlmostEqual(s.states["copy"], want["copy_alone"], places=4)
                idle = {}
                for who, v in s.idle.items():
                    idle[who.cause or "unexplained"] = idle.get(who.cause or "unexplained", 0) + v
                for cause in idle.keys() | want["idle"].keys():
                    self.assertAlmostEqual(idle.get(cause, 0), want["idle"].get(cause, 0), places=4, msg=cause)
                self.assertEqual([u["id"] for u in rec["units"] if u["kind"] == "GPU"], want["gpus"])
                first = rec["advice"][0]
                self.assertEqual(first["cause"], want["main"])
                self.assertIn(want["first"], first["try"])
                self.assertNotIn("torch", json.dumps(rec))
                if "sm_active_mean" in want:
                    self.assertEqual([(x["name"], x["unit"], x["count"], x["most"]) for x in rec["series"]], [("GPU 0 SMs Active", "%", 500, 80)])
                    self.assertAlmostEqual(rec["series"][0]["mean"], want["sm_active_mean"])

    def test_the_fix_saves_no_more_than_was_said(self):
        for name in ("nsys_host", "nsys_copy"):
            rec, fixed = why(PLANTED / f"{name}.sqlite"), why(PLANTED / f"{name}_fixed.sqlite")
            saved = 1 - fixed["metric"]["value"] / rec["metric"]["value"]
            self.assertGreater(saved, 0.1)
            self.assertLessEqual(saved, rec["advice"][0]["at_most"] + 0.002)


class Reading(unittest.TestCase):
    def saved(self, change):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        f = Path(d.name) / "x.sqlite"
        t = nsys_make.host(f)
        change(t)
        t.db.commit()
        t.db.close()
        return f

    def test_the_timeline_page_opens_it(self):
        sys.path.insert(0, str(HERE.parents[3] / "timeline"))
        import timeline_view
        v = timeline_view.open_file(PLANTED / "nsys_host.sqlite")
        self.assertAlmostEqual(v.chain[-1]["end"], 0.5)

    def test_a_saved_answers_timeline_counts_no_idle_time_as_work(self):
        """The GPU ran kernels 40% of the time. The other 60% is waiting, also where nobody knows for what."""
        sys.path.insert(0, str(HERE.parents[3] / "timeline"))
        import timeline_view
        p = timeline_view.open_record({"record": why(PLANTED / "nsys_host.sqlite"), "request": {"file": "nsys_host.sqlite"}, "id": "x", "when": 0}).page()
        work = {s["name"]: s["work"] for s in p["stages"]}
        self.assertAlmostEqual(work.pop("scale"), 0.4, places=3)
        self.assertEqual({n: v for n, v in work.items() if v > 1e-9}, {})
        self.assertEqual(p["kind"], "GPU or stream")

    def test_a_version_without_a_table_or_a_column(self):
        def older(t):
            t.db.executescript("DROP TABLE OSRT_API; DROP TABLE TARGET_INFO_CUDA_DEVICE; DROP TABLE GPU_METRICS; DROP TABLE TARGET_INFO_SESSION_START_TIME;")
        rec = why(self.saved(older))
        self.assertEqual(rec["part"]["clock"]["kind"], "none")
        self.assertTrue(any("--trace=osrt" in c for c in rec["caveats"]))

    def test_a_version_that_does_not_say_which_process_a_kernel_is_of(self):
        rec = why(self.saved(lambda t: t.db.execute("UPDATE CUPTI_ACTIVITY_KIND_KERNEL SET globalPid = NULL")))
        self.assertAlmostEqual(next(c["share"] for c in rec["causes"] if c["id"] == "storage"), 0.30)
        self.assertFalse(any("have no call in the file" in c for c in rec["caveats"]))

    def test_ranges_that_hold_no_gpu_work_are_not_the_steps(self):
        rec = why(self.saved(lambda t: t.db.execute("DELETE FROM NVTX_EVENTS WHERE textId IN (SELECT id FROM StringIds WHERE value LIKE 'step%')")))
        # four of the five: without steps the explained part begins at the first launch, and the first range ended there
        self.assertEqual((rec["steps"], [(r["name"], r["count"]) for r in rec["labels"]]), ([], [("prepare batch", 4)]))

    def test_samples_without_the_table_of_cards_are_all_shown(self):
        rec = why(self.saved(lambda t: t.db.execute("DROP TABLE TARGET_INFO_CUDA_DEVICE")))
        self.assertEqual([x["name"] for x in rec["series"]], ["card 0 SMs Active", "card 1 SMs Active"])
        self.assertTrue(any("which card is which" in c for c in rec["caveats"]))

    def test_a_stream_that_waits_for_another(self):
        def more(t):
            t.db.executescript("""CREATE TABLE CUPTI_ACTIVITY_KIND_SYNCHRONIZATION (syncType INTEGER, deviceId INTEGER, contextId INTEGER, streamId INTEGER, correlationId INTEGER, globalPid INTEGER, eventSyncId INTEGER);
                CREATE TABLE CUPTI_ACTIVITY_KIND_CUDA_EVENT (deviceId INTEGER, contextId INTEGER, streamId INTEGER, correlationId INTEGER, globalPid INTEGER, eventId INTEGER, eventSyncId INTEGER);""")
            t.add("CUPTI_ACTIVITY_KIND_CUDA_EVENT", deviceId=0, contextId=1, streamId=20, correlationId=5, globalPid=100 << 24, eventId=1, eventSyncId=9)
            t.add("CUPTI_ACTIVITY_KIND_SYNCHRONIZATION", syncType=2, deviceId=0, contextId=1, streamId=7, correlationId=6, globalPid=100 << 24, eventSyncId=9)
        self.assertEqual(ml_nsys.read(self.saved(more)).waits, [(0, 7, (100, 6), 20, (100, 5))])

    def test_ranges_that_overlap_are_kept_apart(self):
        def more(t):
            t.range(100, "outer", 0, 300, 60)
            t.range(100, "crosses", 200, 400, 60)
        rec = why(self.saved(more))
        got = {r["name"]: r["time"]["total"] for r in rec["labels"]}
        self.assertEqual((got["outer"], got["crosses"]), (300_000_000, 200_000_000))
        self.assertEqual({r["from"] for r in rec["labels"]}, {"nvtx"})

    def test_a_view_in_place_of_a_table_is_not_run(self):
        """A view can make a query run for ever."""
        def bad(t):
            t.db.executescript("DROP TABLE OSRT_API; CREATE VIEW OSRT_API AS WITH RECURSIVE x(start) AS (SELECT 1 UNION ALL SELECT start + 1 FROM x) SELECT start, start AS end, 0 AS globalTid, 1 AS nameId FROM x;")
        self.assertTrue(why(self.saved(bad))["causes"])

    def test_the_file_is_left_as_it_was(self):
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "a b?#%.sqlite"
            f.write_bytes((PLANTED / "nsys_copy.sqlite").read_bytes())
            why(f)
            self.assertEqual((f.read_bytes(), [x.name for x in Path(d).iterdir()]), ((PLANTED / "nsys_copy.sqlite").read_bytes(), [f.name]))

    def test_other_databases_and_damaged_ones_are_refused_in_words(self):
        with tempfile.TemporaryDirectory() as d:
            other, cut = Path(d) / "other.sqlite", Path(d) / "cut.sqlite"
            db = sqlite3.connect(other)
            db.execute("CREATE TABLE t (a)")
            db.commit()
            db.close()
            cut.write_bytes((PLANTED / "nsys_host.sqlite").read_bytes()[:9000])
            for f, says in ((other, "not one of Nsight Systems"), (cut, "cut.sqlite")):
                with self.assertRaisesRegex(Exception, says):
                    why(f)
        with self.assertRaisesRegex(Exception, "holds no kernel"):
            why(self.saved(lambda t: t.db.executescript("DELETE FROM CUPTI_ACTIVITY_KIND_KERNEL")))


if __name__ == "__main__":
    unittest.main()
