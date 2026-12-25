"""The launch command and page: each view's sentence and sources, the store, and which recordings an answer leads to.

Runs that are made up here say so in what they print. The recordings in launch/examples are real. Needs no GPU, Modal or network.
"""
import base64
import contextlib
import copy
import gzip
import io
import json
import os
import sys
import tempfile
import unittest
import unittest.mock
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "launch"))
import cli  # noqa: E402
import launch_api as api  # noqa: E402
import launch_view as view  # noqa: E402

ALL = 0xFFFFFFFF
LOAD, ADD = "LDG.E R2, [R4]", "FADD R1, R2, R3"


def made(**more):
    """A made-up launch: two SMs, warps that wait 40 of 145 cycles for a load on line 12, and one warp traced whose add has 8 lanes on."""
    sms = [{"sm": s, "warps": 2, "ctas": 2, "t_entry": 0, "t_exit": e, "live": 2} for s, e in ((0, 100), (1, 50))]
    starts = [{"sm": 0, "bin": 0, "n": 1, "at": 0}, {"sm": 0, "bin": 5, "n": 1, "at": 55}, {"sm": 1, "bin": 0, "n": 2, "at": 0}]
    ends = [{"sm": 0, "bin": 10, "n": 2, "at": 200}, {"sm": 1, "bin": 5, "n": 2, "at": 100}]
    close = {"0": {"warps": [{"warp": 0, "cta": 0, "a": 0, "b": 100}, {"warp": 1, "cta": 1, "a": 55, "b": 100}], "waits": [{"warp": 0, "point": 3, "t": 60, "wait": 40}]}}
    point = {"id": 3, "kind": "sb_wait", "row": 1, "text": ADD, "classes": "memory", "producer": LOAD, "producer_row": 0, "loop": None}
    steps = [[0, ALL, ["global", "r", 4, [4096 + 64 * i for i in range(32)]]], [1, 0xFF]]
    return {"look": 1, "made": True, "gpu": "L4", "file": "a.cu", "function": "f", "digest": "ab" * 32, "blocks": 4, "warps_a_block": 1, "inputs": {"n": 4, "grid": [4, 1, 1]}, "made_up": [], "notes": [],
            "rows": {"0": [12, LOAD], "1": [13, ADD], "2": [14, "EXIT"]}, "control": {"0": [1, False, 0, None, [], 0], "1": [4, False, None, None, [0], 0], "2": [5, False, None, None, [], 0]},
            "registers": {"used": 60, "live_peak": 50, "shared_bytes": 0},
            "time": {"each": 10, "end": 100, "warps": 4, "sms": sms, "starts": starts, "ends": ends, "close": close, "points": [point], "slowed": 1.0},
            "trace": [{"warp": 0, "total": 2, "lost": 0, "steps": steps}], **more}


def answer(digest="ab" * 32, function="f", inputs=None, backend="cuda", target="NVIDIA L4"):
    return {"id": "20261224-000000-abcd", "when": 1.0, "request": {"file": "/tmp/my kernels/a.cu"},
            "record": {"backend": backend, "target": {"name": target}, "subject": {"file": "a.cu", "function": function, "digest": digest}, "workload": {"inputs": {"n": "4", "grid": [4, 1, 1]} if inputs is None else inputs}}}


class Home(unittest.TestCase):
    """With a state folder of its own, so nothing of the person's is read or written."""
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        p = unittest.mock.patch.dict(os.environ, {"KERNEL_EXPLORER_HOME": d.name})
        p.start()
        self.addCleanup(p.stop)
        api.OPEN.clear()
        self.home = Path(d.name)

    def run_(self, *argv):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = cli.main(["launch", *argv])
        return code, out.getvalue()

    def file(self, run, name="a.json"):
        f = self.home / name
        f.write_text(json.dumps(run))
        return str(f)


class Views(Home):
    def test_each_sentence_on_a_run_small_enough_to_check(self):
        run = view.sound(made())
        said = {g["view"]: g["headline"] for g in view.glance(run)}
        self.assertIn("28% of their time waiting for line 12 (LDG.E)", said["warps"])            # 40 of 145 cycles
        self.assertIn("Only 63% of the lanes were on. 100% of what was lost is on line 13", said["lanes"])        # 32 and 8 of 64
        self.assertIn("8 times the memory it needs", said["memory"])
        self.assertIn("60 registers leave room for 32 warps", said["registers"])
        self.assertIn("At 56 registers or fewer, 36 would fit", said["registers"])
        self.assertTrue(said["slots"].startswith("Modelled: "))

    def test_shared_memory_is_never_said_to_waste_memory(self):
        own, near = [0, ALL, ["shared", "r", 4, [16 + 4 * i for i in range(32)]]], [1, ALL, ["global", "r", 4, [4096 + 4 * i for i in range(32)]]]
        for steps, says in (([own], "touched only shared memory"), ([own, near], "Every load and store outside shared memory used nearly all it touched.")):
            run = view.sound(made(trace=[{"warp": 0, "total": len(steps), "lost": 0, "steps": steps}]))
            self.assertIn(says, {g["view"]: g["headline"] for g in view.glance(run)}["memory"])
            self.assertEqual([f["name"] for f in view.instruction(run, 0)["facts"] if f["view"] == "memory"], ["Addresses"])
        self.assertEqual([r["row"] for r in view.brief(view.view(run, "memory"), 1)["instructions"]], [1])

    def test_every_number_has_a_source(self):
        for run in [view.sound(made())] + [api.example(k) for k in api.EXAMPLES]:
            for name in view.VIEWS:
                v = view.view(run, name)
                self.assertIn(v["source"], view.KINDS, name)
                self.assertTrue(v["missing"] or v["numbers"], name)
                for n in v["numbers"]:
                    self.assertIn(n["kind"], view.KINDS)
                    self.assertTrue(n["how"])

    def test_the_fields_named_exist(self):
        """A renamed field would leave a number without its source."""
        run = view.sound(made())
        for name in view.VIEWS:
            v = view.view(run, name)
            for n in v["numbers"]:
                if n["kind"] == "unknown":
                    continue
                where, _, last = n["number"].rpartition(".")
                x = v
                for part in where.split(".") if where else ():
                    x = x[part]
                    x = x[0] if isinstance(x, list) else next(iter(x.values())) if part == "units" else x
                for f in last.split(", "):
                    self.assertIn(f, x, f"{name}: {n['number']}")

    def test_a_made_up_run_never_says_measured(self):
        run = view.sound(made())
        self.assertNotIn("measured", [n["kind"] for name in view.VIEWS for n in view.view(run, name)["numbers"]])
        self.assertNotIn("measured", [f["kind"] for r in (0, 1, 2) for f in view.instruction(run, r)["facts"]])
        self.assertIn("MADE UP", self.run_(self.file(made()), "--text")[1])

    def test_slots_say_everywhere_how_little_was_checked(self):
        words = "What it blames lost slots on has never been checked"
        self.assertIn(words, view.view(api.example("gemm"), "slots")["checked"])
        self.assertIn(words, view.view(api.example("choose"), "slots")["checked"])                # also where it can't be shown
        self.assertIn(words, self.run_("gemm", "slots", "--text")[1])
        self.assertIn(words, json.loads(self.run_("gemm", "slots", "--json")[1])["checked"])
        self.assertIn("Modelled: ", self.run_("gemm", "--text")[1])
        self.assertIn("never checked", self.run_("gemm", "--row", "89")[1])
        self.assertIsNone(view.view(api.example("blend"), "slots")["missing"])

    def test_a_unit_timed_on_another_card_says_so(self):
        rows = {r["sass"].split()[0]: r for r in view.view(api.example("particles"), "units")["rows"]}
        self.assertEqual((rows["LDG.E"]["can_from"], rows["S2R"]["can_from"]), ("measured", "elsewhere"))

    def test_one_instruction_across_the_views(self):
        got = view.instruction(view.sound(made()), 0)
        self.assertEqual((got["line"], got["sass"]), (12, LOAD))
        self.assertLessEqual({"warps", "lanes", "memory", "caches", "units"}, {f["view"] for f in got["facts"]})
        self.assertEqual([w["row"] for w in view.instruction(view.sound(made()), 1)["waits_for"]], [0])
        for bad in (99, "0", None, True):
            with self.assertRaises(view.Refused):
                view.instruction(view.sound(made()), bad)

    def test_what_is_missing_is_said_and_stops_nothing(self):
        run = view.sound(made(time=None, trace=None, control={}, notes=["The studio refused this kernel."]))
        got = {g["view"]: g for g in view.glance(run)}
        self.assertEqual(got["warps"]["missing"], "The studio refused this kernel.")
        self.assertEqual(got["warps"]["source"], "unknown")
        self.assertIsNone(got["registers"]["missing"])
        self.assertEqual(self.run_(self.file(made(time=None)), "warps", "--text")[0], 1)

    def test_a_broken_file_is_refused(self):
        for bad in ([], {}, {"look": 1}, {**made(), "rows": {"x": 1}}, {**made(), "gpu": "../../x"}, {**made(), "gpu": "H100"}):
            with self.assertRaises(view.Refused):
                view.sound(bad)
        broken = made()
        del broken["time"]["starts"]
        with self.assertRaises(view.Refused):
            view.glance(view.sound(broken))
        for data in (b"", b"{", b"\x1f\x8bnothing", b"\xff\xfe"):
            with self.assertRaises(view.Refused):
                view.load(data)
        with unittest.mock.patch.object(view, "MOST", 1000), self.assertRaisesRegex(view.Refused, "larger"):
            view.load(gzip.compress(b" " * 5000))


class Command(Home):
    def test_text_and_data_for_every_view(self):
        for name in view.VIEWS:
            code, out = self.run_("gemm" if name == "slots" else "particles", name, "--text")
            self.assertEqual(code, 0, name)
            self.assertIn("Where the numbers come from", out)
            got = json.loads(self.run_("gemm" if name == "slots" else "particles", name, "--json")[1])
            self.assertEqual((got["view"], got["missing"]), (name, None))

    def test_the_view_may_come_first(self):
        """The agent tools put what a view takes after its command."""
        self.assertEqual(self.run_("lanes", "choose", "--json"), self.run_("choose", "lanes", "--json"))
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            self.run_("choose", "nothing", "--json")

    def test_the_agent_tools_commands_work(self):
        """closeups.json is read by perf/closeups.py. Each view's command is run here as it would be there, on an example."""
        rows = json.loads((ROOT / "launch/closeups.json").read_text(encoding="utf-8"))["views"]
        self.assertEqual({r["id"] for r in rows}, {"overview", *view.VIEWS})
        for r in rows:
            self.assertEqual(r["run"][:2], ["explorer.py", "launch"])
            self.assertNotIn("take", r["run"])
            for more in (["--json"], r["text"]):
                self.assertEqual(self.run_(*r["run"][2:], "gemm" if r["id"] == "slots" else "choose", *more)[0], 0, r["id"])

    def test_long_lists_are_cut_and_the_answer_says_so(self):
        out = self.run_("choose", "warps", "--json")[1]
        got = json.loads(out)
        self.assertLess(len(out), 60_000)
        self.assertEqual(got["left_out_of_this_answer"]["SM 10 warps"], 2256 - 8)
        whole = json.loads(self.run_("choose", "warps", "--json", "--all")[1])
        self.assertEqual(len(whole["close"][0]["warps"]), 2256)
        self.assertNotIn("left_out_of_this_answer", whole)

    def test_a_file_is_kept_once_and_found_by_part_of_its_id(self):
        f = self.file(made())
        for _ in range(2):
            key = json.loads(self.run_(f, "--json")[1])["key"]
        self.assertEqual(len(list(api.folder().glob("*.json.gz"))), 1)
        self.assertEqual(json.loads(self.run_(key[7:15], "--json")[1])["key"], key)
        self.assertIn(key[7:], self.run_("--list")[1])
        for bad in ("nothing-here", ""):
            with self.assertRaises(SystemExit):
                self.run_(bad, "--text")

    def test_take_refuses_to_spend_without_a_person(self):
        """No terminal means nobody to ask, so nothing may run."""
        with unittest.mock.patch.object(view.look(), "take", side_effect=AssertionError("it ran")), unittest.mock.patch("sys.stdin", io.StringIO("y\n")), \
                contextlib.redirect_stderr(io.StringIO()), contextlib.redirect_stdout(io.StringIO()):
            self.assertNotEqual(cli.main(["launch", "take", str(ROOT / "perf/backends/cuda/planted/choose.cu")]), 0)
        self.assertFalse(api.folder().exists())


class Answers(Home):
    def test_an_answer_leads_to_the_same_kernel_only(self):
        key = "launch=" + api.keep(view.sound(made()))
        self.assertEqual([(x["key"], x["same_inputs"]) for x in api.matches(answer())], [(key, True)])            # "4" and 4 are one input
        self.assertEqual([x["same_inputs"] for x in api.matches(answer(inputs={"n": 8}))], [False])
        for other in (answer(digest="cd" * 32), answer(function="g"), answer(function=None), answer(backend="tt"), answer(target="NVIDIA A100")):
            self.assertEqual(api.matches(other), [])
        self.assertIn("with other inputs", api.closer(answer(inputs={"n": 8}))[0]["text"])

    def test_without_a_recording_it_says_what_one_costs(self):
        got = api.closer(answer())[0]
        self.assertIsNone(got["page"])
        self.assertIn("2 to 4 cents and asks first", got["text"])
        self.assertIn("launch take '/tmp/my kernels/a.cu' --function f", got["command"])
        self.assertEqual(api.closer(answer(backend="cpu")), [])

    def test_why_and_the_timeline_page_show_it(self):
        history = api.history()
        run = api.example("choose")
        kept = answer(run["digest"], run["function"], run["inputs"])
        self.assertEqual([c["page"] for c in history.closer(kept)], ["/launch/#example=choose"])
        kept["record"]["backend"] = "nothing"
        self.assertEqual(history.closer(kept), [])


class Page(Home):
    def test_it_opens_on_a_run_that_fills_every_view(self):
        first = next(iter(api.EXAMPLES))
        self.assertEqual([g["view"] for g in view.glance(api.example(first)) if g["missing"]], [], first)
        self.assertIn(f"example={first}", (ROOT / "launch/web/launch.js").read_text())

    def test_a_wrong_file_says_how_to_make_a_right_one(self):
        for data in (b"not a launch", b"{}"):
            with self.assertRaisesRegex(view.Refused, r"costs 2 to 4 cents and asks first: python3 \S.*/explorer\.py launch take KERNEL\.cu -o FILE"):
                view.sound(view.load(data))

    def test_its_calls(self):
        s = api.API["state"]({})
        self.assertEqual((len(s["examples"]), s["kept"]), (len(api.EXAMPLES), []))
        got = api.API["open"]({"name": "a.json", "data": base64.b64encode(json.dumps(made()).encode()).decode()})
        self.assertTrue(got["made"])
        self.assertEqual(got["listing"][0], [0, 12, LOAD])
        for name in view.VIEWS:
            self.assertEqual(api.API["view"]({"key": got["key"], "view": name})["view"], name)
        self.assertEqual(api.API["row"]({"key": got["key"], "row": 1})["row"], 1)
        json.dumps(got, allow_nan=False)
        for name, body in (("open", {"key": "launch=../../x"}), ("open", {"key": "example=x"}), ("open", {"data": "!"}), ("open", {"path": "/nowhere"}), ("view", {"key": got["key"], "view": "x"}),
                           ("view", {"key": got["key"], "view": "slots", "warps": "9"}), ("view", {"key": got["key"], "view": "slots", "answered": "x"}), ("row", {"key": got["key"]}), ("view", {})):
            with self.assertRaises(view.Refused, msg=(name, body)):
                api.API[name](copy.deepcopy(body))

    def test_the_kernels_text_comes_only_from_the_same_file(self):
        self.assertIn("switch (i & 3)", api.example("choose")["source"])
        self.assertIsNone(api.example("wide104")["source"])
        self.assertIsNone(api.sourced(view.sound(made(file="choose.cu")))["source"])

    def test_the_examples_hold_nothing_private(self):
        for f in (ROOT / "launch/examples").glob("*.gz"):
            self.assertNotRegex(gzip.decompress(f.read_bytes()).decode(), r"GPU-[0-9a-f]{8}|[Ss]erial|/Users/|/home/|modal\.run|ap-[A-Za-z0-9]{10}|@[a-z]+\.")


if __name__ == "__main__":
    unittest.main()
