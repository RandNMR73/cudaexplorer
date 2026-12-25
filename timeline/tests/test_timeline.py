"""The timeline page's reasoning on runs small enough to work out by hand, its calls, and that a saved answer opens too."""
import base64
import copy
import json
import os
import random
import re
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "timeline"))
import cli  # noqa: E402
import timeline_api as api  # noqa: E402
import timeline_view as view  # noqa: E402
from timeline_view import GAP, WAIT, WORK, Trace, View  # noqa: E402

PLANTED = ROOT / "perf/backends/trace/planted"


def made(lanes, places=None, **kw):
    """A run from {worker: [(stage, seconds, state)]}; a first entry of (None, seconds, None) starts the worker later."""
    spans = []
    for w, ss in lanes.items():
        t = 0.0
        for name, d, state in ss:
            if state:
                spans.append((w, name, t, t + d, state))
            t += d
    return Trace("Test", "k", places or {w: w for w in lanes}, spans, **kw)


# b waits for a's load, which ends at 6; then b's own mix runs to 10.
TWO = {"a": [("load", 6, WORK), ("rest", 1, WORK)], "b": [("load", 2, WORK), ("mix", 4, WAIT), ("mix", 4, WORK)]}


def steps(v):
    return [(s["worker"], v.name(s["path"]), s["state"], s["start"], s["end"], s["by"]) for s in v.chain]


class Chain(unittest.TestCase):
    def test_it_goes_from_a_wait_to_the_work_that_ended_it(self):
        self.assertEqual(steps(View(made(TWO), "t")), [("a", "load", WORK, 0, 6, "released"), ("b", "mix", WORK, 6, 10, "last")])

    def test_the_time_between_a_release_and_the_waits_end_is_a_wait(self):
        late = {**TWO, "b": [("load", 2, WORK), ("mix", 5, WAIT), ("mix", 4, WORK)]}
        late["a"] = [("load", 6, WORK), ("rest", 3, WORK)]
        self.assertEqual(steps(View(made(late), "t")), [("a", "load", WORK, 0, 6, "released"), ("b", "mix", WAIT, 6, 7, "same"), ("b", "mix", WORK, 7, 11, "last")])

    def test_a_wait_nobody_ended_stays_on_its_own_worker(self):
        v = View(made({"a": [("x", 1, WORK), ("y", 3, WAIT), ("y", 1, WORK)], "b": [("x", 1, WORK)]}), "t")
        self.assertEqual([s[:3] for s in steps(v)], [("a", "x", WORK), ("a", "y", WAIT), ("a", "y", WORK)])
        got = v.wait("a", 1)
        self.assertEqual((got["by"], got["at"]), ([], None))

    def test_a_worker_that_took_over_a_place_leads_to_the_one_before(self):
        v = View(made({"first": [("x", 4, WORK)], "second": [(None, 5, None), ("y", 5, WORK)]}, {"first": "SM 0", "second": "SM 0"}), "t")
        self.assertEqual(steps(v), [("first", "x", WORK, 0, 4, "replaced"), ("second", "", "before", 4, 5, "same"), ("second", "y", WORK, 5, 10, "last")])

    def test_it_covers_the_run_once_whatever_the_run(self):
        rnd = random.Random(5)
        for n in range(200):
            lanes = {f"w{i}": [(None, rnd.randrange(3), None)] + [(rnd.choice("pqr"), rnd.randrange(1, 6), rnd.choice((WORK, WORK, WAIT, GAP))) for _ in range(rnd.randrange(1, 9))]
                     for i in range(rnd.randrange(1, 6))}
            v = View(made(lanes, {w: f"SM {rnd.randrange(3)}" for w in lanes}), "t")
            self.assertAlmostEqual(v.chain[0]["start"], 0, msg=n)
            self.assertAlmostEqual(v.chain[-1]["end"], v.trace.length, msg=n)
            for a, b in zip(v.chain, v.chain[1:]):
                self.assertAlmostEqual(a["end"], b["start"], msg=n)
            self.assertAlmostEqual(sum(r["share"] for r in v.by_stage()), 1, msg=n)

    def test_the_planted_runs(self):
        gate = view.open_file(PLANTED / "gate.txt")
        self.assertEqual(gate.by_stage()[0]["stage"], "load")
        self.assertGreater(gate.by_stage()[0]["share"], 0.8)
        layers = [s[0] for s in steps(view.open_file(PLANTED / "layers.txt")) if s[2] == WORK]
        self.assertEqual(layers, [f"worker {i}" for i in range(12)])                    # each layer's own straggler

    def test_who_held_the_others_up(self):
        v = View(made({"slow": [("load", 9, WORK)], "a": [("load", 2, WORK), ("mix", 7, WAIT), ("mix", 1, WORK)], "b": [("load", 4, WORK), ("mix", 5, WAIT), ("mix", 1, WORK)]}), "t")
        got = v.blockers(5)
        self.assertEqual([(b["worker"], b["stage"], round(b["held"] / 1e9, 6), b["waits"], round(b["median"] / 1e9, 6)) for b in got], [(v.number["slow"], "load", 12, 2, 4)])
        self.assertEqual(View(made(TWO, aligned=False), "t").blockers(5), [])

    def test_a_wait_counts_for_the_stage_that_caused_it(self):
        """a loads for 6 while b, which is quicker, waits 4 of them; the wait is recorded in b's next stage, mix. The run is 10 long, on two places."""
        v = View(made(TWO), "t")
        got = {v.name(p): round(x, 6) for p, x in v.caused().items()}
        self.assertEqual(got["load"], 0.2)                              # 4 of 20 place-seconds
        self.assertEqual(got["mix"], 0.15)                              # a was done after 7, and mix ran on to 10
        self.assertNotIn("rest", got)

    def test_why_and_the_page_name_the_same_stage(self):
        """b's wait is recorded in mix and was for a's load: 4 of 20 place-seconds, worked out by hand. Then the planted files, where the page's headline names a stage."""
        import trace_stages

        def evidence(t, f):
            return next((c["evidence"] for c in trace_stages.explain(t, f)["causes"] if c["id"] == "sync"), "")
        self.assertIn("stood still the most for load, 20.0% of the run", evidence(made(TWO), PLANTED / "layers.txt"))
        self.assertIn("recorded in mix (20.0% of the run), and the file doesn't show which", evidence(made(TWO, complete=False), PLANTED / "layers.txt"))
        seen = 0
        for f in sorted([*PLANTED.glob("*.txt"), *PLANTED.glob("*.json")]):
            try:
                v = view.open_file(f)
            except (view.Refused, view.NotATrace):
                continue                                    # the answers file is in the same folder
            page, why = (re.search(r"the most for (.+?), (\d+)", x) for x in (v.answer, evidence(v.trace, f)))
            if page and why:
                seen += 1
                self.assertEqual(page[1], why[1], f.name)
                self.assertAlmostEqual(float(page[2]), float(why[2]), delta=1, msg=f.name)
        self.assertGreaterEqual(seen, 1)

    def test_a_place_called_process_has_a_plural(self):
        import trace_stages
        said = json.dumps(trace_stages.explain(made(TWO, place="process"), PLANTED / "layers.txt"))
        self.assertIn("The processes spent", said)
        self.assertNotIn("processs", said)

    def test_no_stage_saves_more_than_it_takes_and_holds_up(self):
        for f in sorted(PLANTED.glob("*.txt")):
            v = view.open_file(f)
            if not v.whole:
                continue
            for s in v.page()["stages"]:
                for most in [(s.get("saves") or {}).get("high", 0)]:
                    self.assertLessEqual(most, s["work"] + s["held"] + 1e-6, f"{f.name}: {s['name']}")

    def test_the_headline_starts_with_the_waiting_where_most_of_the_time_is_that(self):
        said = view.open_file(PLANTED / "layers.txt").answer
        self.assertRegex(said, r"working 17% of the time and waiting for others.* 83% of it")
        self.assertLess(said.index("waiting"), said.index("none of them") if "none of them" in said else len(said))

    def test_nothing_is_said_when_the_file_cannot_show_it(self):
        for how, why in (({"aligned": False}, "own start"), ({"complete": False}, "not every")):
            v = View(made(TWO, **how), "t")
            self.assertIsNone(v.page()["chain"])
            self.assertIn(why, v.answer)
            self.assertEqual((v.wait("b", 1)["by"], v.blockers(5)), ([], []))


class Page(unittest.TestCase):
    def test_every_piece_is_drawn_once_and_lanes_never_overlap(self):
        for f in ("layers.txt", "stairs.json", "hub.json"):
            v = view.open_file(PLANTED / f)
            p, seen = v.page(), 0
            for place in p["places"]:
                for lane in place["lanes"]:
                    rows = [lane[i:i + 6] for i in range(0, len(lane), 6)]
                    seen += len(rows)
                    for a, b in zip(rows, rows[1:]):
                        self.assertLessEqual(a[1], b[0] + 1e-3)
            self.assertEqual(seen, p["pieces"])
            json.dumps(p, allow_nan=False)

    def test_workers_at_once_get_a_lane_each_and_others_share(self):
        v = View(made({"a": [("x", 4, WORK)], "b": [("x", 9, WORK)], "c": [(None, 5, None), ("x", 2, WORK)]}, dict.fromkeys("abc", "SM 0")), "t")
        self.assertEqual(v.lanes(), [("SM 0", [["a", "c"], ["b"]])])

    def test_what_is_left_out_is_said(self):
        was, view.MOST_DRAWN = view.MOST_DRAWN, 10
        try:
            p = view.open_file(PLANTED / "layers.txt").page()
        finally:
            view.MOST_DRAWN = was
        self.assertIn("are drawn", p["caveats"][0])
        self.assertLessEqual(sum(len(x) // 6 for q in p["places"] for x in q["lanes"]), 10)

    def test_a_wait_that_ended_with_several_names_them(self):
        got = View(made({"a": [("x", 5, WORK)], "b": [("y", 5, WORK)], "c": [("z", 5, WAIT), ("z", 1, WORK)]}), "t").wait("c", 0)
        self.assertEqual([b["stage"] for b in got["by"]], ["x", "y"])

    def test_times_read_well(self):
        self.assertEqual([view.span(x) for x in (0, 12, 999.6, 3400, 1.25e6, 2.1e9)], ["0 ns", "12 ns", "1e+03 ns", "3.4 µs", "1.25 ms", "2.1 s"])


class Calls(unittest.TestCase):
    def send(self, *names):
        return {"files": [{"name": Path(n).name, "data": base64.b64encode(Path(n).read_bytes()).decode()} for n in names]}

    def test_a_file_from_the_browser_and_a_click_on_a_wait(self):
        got = api.opened(self.send(PLANTED / "gate.txt"))
        w = api.wait({"id": got["id"], "worker": got["waits"][0]["worker"], "piece": got["waits"][0]["piece"]})
        self.assertEqual((w["stage"], w["by"][0]["stage"]), ("mix", "load"))
        self.assertEqual(api.opened({"id": got["id"]})["title"], "gate.txt")

    def test_every_example_opens(self):
        for k, (_, _, _, made_up) in api.EXAMPLES.items():
            self.assertEqual(api.opened({"example": k})["made"], made_up, k)

    def test_a_trace_and_its_summary_together(self):
        with tempfile.TemporaryDirectory() as d:
            ev = [{"ph": "X", "name": "x", "ts": 0, "dur": 50, "args": {"sm": i, "block": i, "warp": 0}} for i in range(2)]
            Path(d, "r.json").write_text(json.dumps({"traceEvents": ev}))
            Path(d, "r_summary.json").write_text(json.dumps({"blocks": 2}))
            self.assertFalse(api.opened(self.send(f"{d}/r.json"))["complete"])
            self.assertTrue(api.opened(self.send(f"{d}/r.json", f"{d}/r_summary.json"))["complete"])
            with self.assertRaisesRegex(view.Refused, "together with the trace"):
                api.opened(self.send(f"{d}/r_summary.json"))

    def test_refusals_are_in_words(self):
        for body in ({}, {"id": "gone"}, {"example": "no"}, {"record": "zzz"}, {"path": "/no/such"}, {"files": [{"name": "a", "data": "%%"}]},
                     {"files": [{"name": "../../a.txt", "data": base64.b64encode(b"hello").decode()}]}):
            with self.assertRaises(view.Refused, msg=body):
                api.opened(body)
        got = api.opened({"example": "gate"})
        for body in ({"id": "gone"}, {"id": got["id"], "worker": 99, "piece": 0}, {"id": got["id"], "worker": 0, "piece": -1}, {"id": got["id"], "worker": "0", "piece": 0}):
            with self.assertRaises(view.Refused, msg=body):
                api.wait(body)


class Records(unittest.TestCase):
    def setUp(self):
        self.home = tempfile.TemporaryDirectory()
        self.addCleanup(self.home.cleanup)
        was = os.environ.get("KERNEL_EXPLORER_HOME")
        os.environ["KERNEL_EXPLORER_HOME"] = self.home.name
        self.addCleanup(lambda: os.environ.pop("KERNEL_EXPLORER_HOME") if was is None else os.environ.update(KERNEL_EXPLORER_HOME=was))

    def test_a_saved_answer_shows_the_same_run_as_its_file(self):
        import trace_stages
        file = PLANTED / "gate.txt"
        rec = trace_stages.explain(view.trace_read.read(file), file)
        k = api.history().save(rec, {"file": str(file)}, None)
        self.assertEqual([r["id"] for r in api.state({})["records"]], [k["id"]])
        mine, its = api.opened({"record": k["id"]}), view.open_file(file).page()
        self.assertEqual([(s["name"], round(s["share"], 9)) for s in mine["stages"]], [(s["name"], round(s["share"], 9)) for s in its["stages"]])
        self.assertEqual(mine["chain"]["by"][0]["stage"], "load")
        self.assertEqual(mine["answer"], rec["answer"])

    def test_one_that_does_not_say_whether_it_is_whole_claims_no_chain(self):
        import trace_stages
        rec = trace_stages.explain(view.trace_read.read(PLANTED / "gate.txt"), PLANTED / "gate.txt")
        old = copy.deepcopy(rec)
        del old["timeline"]
        self.assertIsNone(view.open_record({"record": old}).chain)
        for cause, name, state in (("memory", "first fetch", WAIT), (None, "waiting for the DMA engine", WAIT), ("transfer", "copy", WORK), (None, "add", WORK), (None, trace_stages.BETWEEN, GAP)):
            one = {**rec, "spans": [{**rec["spans"][0], "cause": cause, "name": name}]}
            self.assertEqual(view.from_record({"record": one}).spans[0][4], state, name)
        with self.assertRaisesRegex(view.Refused, "no timeline"):
            view.open_record({"record": {**rec, "spans": []}})

    def test_a_marked_kernel_on_a_card_keeps_its_stages_over_time(self):
        for at in (ROOT / "perf", ROOT / "perf/backends/cuda"):
            if str(at) not in sys.path:
                sys.path.append(str(at))
        import cuda_stages
        warps = [{"warp": i, "sm": i // 2, "t_entry": 0, "t_exit": 1000 if i == 3 else 100} for i in range(4)]
        ticks = [{"warp": i, "name": n, "fire": 0, "t": t} for i in range(4) for n, t in (("a", 10), ("b", 50))]
        got, said = cuda_stages.shown(cuda_stages.timeline("k", ticks, warps, [{"warp": 0, "t": 90, "wait": 30}], 2040, 4), {"SM 0"})
        self.assertEqual([(u["id"], u["parent"]) for u in got["units"]], [("SM 1", None), ("warp 0", "SM 0"), ("warp 1", "SM 0"), ("warp 2", "SM 1"), ("warp 3", "SM 1")])
        self.assertEqual({s["name"] for s in got["spans"]}, {"before the first mark", "a", "b"})
        self.assertEqual([s["cause"] for s in got["spans"]].count("sync"), 1)
        self.assertEqual(said, [])


class Text(unittest.TestCase):
    def test_the_command_says_what_the_page_says(self):
        v = view.open_file(PLANTED / "gate.txt")
        text = cli.show(v)
        self.assertTrue(text.startswith(v.answer))
        self.assertIn("probably ended by worker 2 on SM 2, in load", text)
        self.assertIn("own start", cli.show(View(made(TWO, aligned=False), "t")))


if __name__ == "__main__":
    unittest.main()
