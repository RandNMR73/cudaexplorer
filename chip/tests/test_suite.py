"""The chip design suite: what is read from a folder, saving, the rules for stages, and Check and Simulate on designs with a known fault. About a minute, no network.
Without Verilator, only what needs no tool runs.

    python3 chip/tests/test_suite.py
"""
import importlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
PLANTED = ROOT / "chip/tests/planted"
sys.path[:0] = [str(ROOT / "chip"), str(ROOT / "cpu")]
from chipsuite import Refused, api, asks, folder, stages, verilator, verilog  # noqa: E402

HERE = verilator.tool().path
STAGE = '''from chipsuite import Refused
from chipsuite.stages import Tool
TITLE, ORDER, TOOL, SHOWS, PROVES, PROVES_NOT = "Try", 1, "a tool", "A thing.", "One thing.", "Another."
OPTIONS = {"n": {"default": 2, "about": "how many", "values": [1, 2, 3]}}
def tools(): return [Tool("thing", %r, "", "make one")]
def run(job):
    %s
'''


class Case(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="suite-test-")).resolve()
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        env = mock.patch.dict(os.environ, {"KERNEL_EXPLORER_HOME": str(self.tmp / "home")})
        env.start()
        self.addCleanup(env.stop)

    def design(self, **files):
        """A folder with these files: a_sv="..." is a.sv."""
        at = self.tmp / "design"
        at.mkdir(exist_ok=True)
        for name, text in files.items():
            (at / name.replace("_DOT_", ".")).write_text(text)
        return folder.Folder(at)

    def stage(self, body, tool="/bin/sh", name="tried"):
        at = self.tmp / "stages" / name
        at.mkdir(parents=True, exist_ok=True)
        (at / "stage.py").write_text(STAGE % (tool, body))
        where = mock.patch.object(stages, "STAGES", self.tmp / "stages")
        where.start()
        self.addCleanup(where.stop)
        stages._loaded.clear()
        stages._tools.clear()
        self.addCleanup(stages._loaded.clear)
        self.addCleanup(stages._tools.clear)


class WaysOn(Case):
    """What a refusal says to a person at the page, to one at a terminal, and to the page itself."""

    def test_a_refusal_has_the_words_for_each(self):
        err = Refused("Which clock period?", asks("period_ns", 3.6, "twice the slowest path", always="period_ns"))
        self.assertEqual((err.plain, str(err)), ("Which clock period?", "Which clock period? Give period_ns=3.6 (twice the slowest path), or period_ns in chip.json."))
        self.assertEqual(str(Refused("Too large.", asks("top", stage="gates"))), "Too large. Run Gates with top=NAME.")
        self.assertEqual((str(Refused("Run Gates first.", asks(stage="gates"))), str(Refused("No.")), Refused("No.").ask), ("Run Gates first.", "No.", None))

    def test_the_page_is_told_what_would_help(self):
        self.stage('''raise Refused("Which one?", __import__("chipsuite").asks("n", 3))''')
        self.stage("job.earlier('tried')", name="after")
        d = self.design(a_DOT_sv="module a; endmodule")
        folder.add(str(d.path))
        for stage, want in (("tried", ("Which one?", {"option": "n", "value": 3})), ("after", ("Run Try first: this stage goes on from what it makes.", {"stage": "tried"}))):
            job = api.run({"design": d.key, "stage": stage})["job"]
            while (got := stages.look(job))["state"] == "running":
                time.sleep(0.02)
            self.assertEqual((got["error"], got["ask"]), want)
        got = api.run({"design": d.key, "stage": "tried", "options": {"n": 9}})
        self.assertEqual((got["refused"], got["ask"]), ("n can't be 9. It can be: 1, 2, 3.", {"option": "n"}))

    def test_every_option_has_a_plain_name(self):
        for s in stages.every():
            for k, o in s.get("OPTIONS", {}).items():
                self.assertTrue(o.get("label"), f"{s.id}: {k}")
                self.assertNotRegex(o["label"] + o["about"], r"_ns|=NAME")

    def test_the_examples_say_how_fast_they_should_be(self):
        self.assertEqual([folder.Folder(p).period_ns for p in folder.SHIPPED], [4, 20])

    def test_layout_offers_the_largest_block_without_a_memory(self):
        block = lambda title, cells, *inside: {"title": title, "all": {"cells": cells}, "inside": list(inside)}                 # noqa: E731
        layout = stages.find("layout").module
        tree = block("chip", 900, block("grid (GRID=8)", 700, block("unit", 10)), block("pad", 5), block("control", 90))
        self.assertEqual(layout.without_memories({"blocks": tree, "memories": [{"whole": True, "module": "pad"}, {"whole": False, "module": "grid"}]}), ("grid (GRID=8)", 700))
        self.assertEqual(layout.without_memories({"blocks": block("chip", 9), "memories": [{"whole": True, "module": "chip"}]}), (None, 0))
        self.assertEqual(layout.without_memories({"blocks": tree, "memories": [{"whole": True}]}), (None, 0))                  # a result from before Gates said where

    def test_layout_says_how_long_a_large_block_takes_and_offers_a_small_one(self):
        layout, d = stages.find("layout").module, folder.Folder(folder.SHIPPED[1])
        block = lambda title, cells, *inside: {"title": title, "all": {"cells": cells}, "inside": list(inside)}                 # noqa: E731
        data = lambda cells, *inside: {"top": "grid", "blocks": block("grid", cells, *inside)}                                 # noqa: E731
        with self.assertRaises(Refused) as got:
            layout.ready(d, data(41491), False)
        self.assertEqual(got.exception.plain, "This block has 41,491 cells, and laying it out takes over ten minutes, perhaps 25, with half of this computer's cores busy. "
                         "It can be stopped at any time, but then nothing is kept.")
        ask = got.exception.ask
        self.assertEqual((ask["stage"], ask["value"], ask["other"]), ("gates", "grid (GRID=2)", {"option": "large", "value": True, "do": "Lay out all 41,491 cells"}))
        self.assertIn("Run Gates with top='grid (GRID=2)'", str(got.exception))
        self.assertTrue(str(got.exception).endswith("Or: Give large=true."))
        self.assertEqual(layout.ready(d, data(41491), True), "; 41,491 cells, usually over ten minutes, perhaps 25 in all")
        self.assertEqual([layout.lasts(n) for n in (200, 890, 3128, 12722)], ["under a minute", "under a minute", "about 2 minutes", "about 8 minutes"])
        with self.assertRaises(Refused) as got:                            # a block of the design that is small enough comes before the one chip.json names
            layout.ready(d, data(9000, block("memory", 6000), block("chip", 4000)), False)
        self.assertEqual(got.exception.ask["value"], "chip")
        small = {**data(9000), "given": {"GRID": 2}}
        with self.assertRaises(Refused) as got:                            # it is the small one already
            layout.ready(d, small, False)
        self.assertEqual(got.exception.ask["option"], "large")

    def test_another_stage_says_that_it_is_layout_that_asks(self):
        stages.find("layout")
        f = importlib.import_module("chip_stage_layout.run").for_layout
        self.assertEqual(f({"option": "period_ns"}), {"option": "period_ns", "stage": "layout"})
        self.assertEqual(f({"option": "top", "stage": "gates", "other": {"option": "large"}}), {"option": "top", "stage": "gates", "other": {"option": "large", "stage": "layout"}})
        self.assertEqual((f(None), f({"stage": "gates"})), (None, {"stage": "gates"}))

    def test_openroad_gets_half_of_the_cores(self):
        stages.find("layout")
        self.assertEqual(importlib.import_module("chip_stage_layout.run").THREADS, max(1, os.cpu_count() // 2))

    def test_power_does_not_take_the_run_of_another_size(self):
        other = stages.find("power").module.other_size
        ports = {"a": {"direction": "input", "bits": [2, 3]}, "q": {"direction": "output", "bits": [4]}}
        self.assertEqual([other({"N": 2}, ports, {"dut.a": n}, "dut.") for n in (8, 2)] + [other({}, ports, {"dut.a": 8}, "dut.")], [True, False, False])

    def test_power_reads_names_with_brackets(self):
        stages.find("power")
        file = self.tmp / "run.json"
        file.write_text('Warning: a thing\n[\n{"name": "u1/a\\[1\\]$_DFF_", "internal": 1e-6, "switching": 2e-6, "leakage": 3e-9}\n]\n')
        self.assertEqual(importlib.import_module("chip_stage_power.energy").table(file), {"u1/a[1]$_DFF_": (1e-6, 2e-6, 3e-9)})

    def test_a_block_can_have_other_parameters(self):
        d = folder.Folder(folder.SHIPPED[1])
        self.assertEqual((d.small, d.block("grid"), d.block("grid(GRID=2, OVERLAP=0)")), ("grid (GRID=2)", ("grid", {}), ("grid", {"GRID": 2, "OVERLAP": 0})))
        for text, why in (("nobody", "There is no block nobody"), ("grid (GRIT=2)", "grid has no parameter GRIT"), ("grid (GRID=$(x))", "grid has no parameter"), ("grid; x", "There is no block")):
            self.assertIn(why, d.block(text)[1])
            self.assertIsNone(d.block(text)[0])
        self.assertIn("small should be", self.design(a_DOT_sv="module a; endmodule", chip_DOT_json='{"small": "b"}').wrong[0]["text"])


class Reading(Case):
    def test_modules_ports_and_parameters(self):
        got = verilog.modules('''// module not_me (input x);
module a import p::*; #(parameter int N = 4, M = $clog2(8), localparam K = 1) (input logic clk, rst, input p::t [N-1:0] in[2], output logic [7:0] out);
  string s = "module nor_me"; b #(.N(N)) one (.*);
endmodule
module b (x, y); input x; output [3:0] y; parameter P = 1; assert property (x); endmodule''')
        self.assertEqual([(m["name"], m["line"], m["params"]) for m in got], [("a", 2, ["N", "M"]), ("b", 5, ["P"])])
        self.assertEqual([(p["name"], p["way"]) for p in got[0]["ports"]], [("clk", "input"), ("rst", "input"), ("in", "input"), ("out", "output")])
        self.assertEqual([(p["name"], p["way"]) for p in got[1]["ports"]], [("x", "input"), ("y", "output")])
        self.assertIn("b", got[0]["uses"])
        self.assertEqual(got[1]["checks"], 1)

    def test_a_folder_without_settings_is_guessed_and_says_so(self):
        f = self.design(z_DOT_sv="package z; endpackage", a_DOT_sv="module a(input clk_i, input rst_ni); b u(.*); endmodule", b_DOT_sv="module b(input clk_i, rst_ni); import y::*; endmodule",
                        y_DOT_sv="package y; localparam q = z::r; endpackage", a_tb_DOT_sv="module a_tb; a dut(); endmodule")
        self.assertEqual((f.top, f.clock, f.reset, f.reset_low, f.bench_files, f.bench_top), ("a", "clk_i", "rst_ni", True, ["a_tb.sv"], "a_tb"))
        self.assertEqual(f.files, ["z.sv", "y.sv", "a.sv", "b.sv"])
        self.assertEqual(set(f.guessed), {"top", "clock", "reset", "testbench", "testbench's top"})
        self.assertEqual(f.wrong, [])

    def test_settings_have_the_last_word_and_faults_have_lines(self):
        files = {"a_DOT_sv": "module a(input c, r); endmodule\nmodule b(input c); endmodule"}
        f = self.design(chip_DOT_json='{"top": "a", "clock": "c", "reset": "!r", "parameters": {"N": 3}}', **files)
        self.assertEqual((f.top, f.clock, f.reset, f.reset_low, f.parameters, f.guessed, f.wrong), ("a", "c", "r", True, {"N": 3}, [], []))
        f = self.design(chip_DOT_json='{\n "top": "nobody",\n "clok": "c",\n "files": ["../x.sv"],\n "parameters": {"N": "$(x)"}}', **files)
        self.assertEqual({m["line"] for m in f.wrong} - {None}, {3, 4, 5})
        self.assertEqual(self.design(chip_DOT_json='{\n "top": "nobody"}', **files).wrong[0]["line"], 2)
        f = self.design(chip_DOT_json='{\n "top": ,}', **files)
        self.assertEqual((f.wrong[0]["file"], f.wrong[0]["line"]), ("chip.json", 2))
        self.assertRaises(Refused, f.check)

    def test_two_possible_tops_are_not_guessed(self):
        f = self.design(a_DOT_sv="module a; endmodule module b; endmodule")
        self.assertIsNone(f.top)
        self.assertIn("a, b", f.wrong[0]["text"])

    def test_the_shipped_designs_are_right(self):
        for p in folder.SHIPPED:
            f = folder.Folder(p)
            self.assertEqual((f.wrong, f.shipped), ([], True), p)


class Saving(Case):
    def test_only_when_the_file_is_as_it_was(self):
        f = self.design(a_DOT_sv="module a; endmodule\n")
        got = f.read("a.sv")
        self.assertTrue(f.save("a.sv", "module a; wire x; endmodule\n", got["hash"])["saved"])
        (f.path / "a.sv").write_text("// an agent was here\n")
        again = f.save("a.sv", "mine", folder.hashed(b"module a; wire x; endmodule\n"))
        self.assertEqual((again["saved"], again["now"]["text"], (f.path / "a.sv").read_text()), (False, "// an agent was here\n", "// an agent was here\n"))
        self.assertFalse(f.save("a.sv", "mine", None)["saved"])                             # said to be new, but there
        self.assertTrue(f.save("new.sv", "module n; endmodule", None)["saved"])
        os.unlink(f.path / "new.sv")
        self.assertEqual(f.save("new.sv", "x", folder.hashed(b"module n; endmodule")), {"saved": False, "now": None})
        self.assertEqual([p.name for p in f.path.iterdir()], ["a.sv"])                       # nothing left behind

    def test_never_outside_the_folder(self):
        f = self.design(a_DOT_sv="module a; endmodule\n")
        outside = self.tmp / "outside.sv"
        outside.write_text("keep me")
        (f.path / "link.sv").symlink_to(outside)
        (f.path / "up").symlink_to(self.tmp)
        for name in ("../outside.sv", str(outside), "link.sv", "up/outside.sv", "up/new.sv", "", ".", "a\0.sv", "x/../../outside.sv"):
            for was in (None, folder.hashed(b"keep me")):
                self.assertRaises(Refused, f.save, name, "gone", was)
            self.assertRaises(Refused, f.read, name)
        for name in ("run.sh", "stage.py", ".hidden.sv", ".git/x.sv", "nowhere/a.sv", "noend"):
            self.assertRaises(Refused, f.save, name, "x", None)
        self.assertEqual((outside.read_text(), sorted(p.name for p in self.tmp.iterdir())), ("keep me", ["design", "outside.sv"]))
        self.assertEqual(folder.Folder(f.path).names, ["a.sv"])                              # nor is a link out shown

    def test_an_example_is_copied_not_changed(self):
        f = folder.Folder(folder.SHIPPED[0])
        self.assertRaises(Refused, f.save, "fifo.sv", "x", f.read("fifo.sv")["hash"])
        mine = folder.create(self.tmp / "mine", f)
        self.assertEqual((mine.names, mine.shipped, mine.top), (f.names, False, "fifo"))
        self.assertRaises(Refused, folder.create, self.tmp / "mine")                         # not empty
        self.assertRaises(Refused, folder.create, self.tmp / "no/where")
        self.assertRaises(Refused, folder.add, "relative")
        (self.tmp / "empty").mkdir()
        self.assertRaises(Refused, folder.add, self.tmp / "empty")
        self.assertEqual(folder.listed(), [mine.path])
        folder.forget(mine.key)
        self.assertEqual((folder.listed(), mine.path.is_dir()), ([], True))


class Rules(Case):
    def test_the_stages_here_are_right_and_in_order(self):
        got = [s.described() for s in stages.every()]
        self.assertEqual([s.fault for s in stages.every() if s.fault], [])
        self.assertEqual([s["title"] for s in got], ["Check", "Simulate", "Prove", "Gates", "Layout", "Layout checks", "Timing", "Power"])
        for s in got:
            self.assertTrue(s["shows"].endswith("."), s["id"])
            self.assertTrue(s["ready"] or s["why"], s["id"])

    def test_a_missing_tool_is_named_and_nothing_runs(self):
        self.stage("1/0", tool=None)
        s = stages.find("tried").described()
        self.assertEqual((s["ready"], s["why"]), (False, "Needs a tool. Not on this computer: thing."))
        with self.assertRaisesRegex(Refused, "Needs a tool.*It would show a thing"):
            stages.run("tried", self.design(a_DOT_sv="module a; endmodule"))

    def test_a_broken_stage_stops_no_other(self):
        self.stage("return {'status': 'pass', 'answer': 'Fine.'}")
        self.stage("return [", name="broken")
        got = {s.id: s for s in stages.every()}
        self.assertIn("doesn't load: SyntaxError", got["broken"].fault)
        d = self.design(a_DOT_sv="module a; endmodule")
        self.assertEqual(stages.run("tried", d)["answer"], "Fine.")
        self.assertRaises(Refused, stages.run, "broken", d)

    def test_a_result_may_not_say_more_than_it_knows(self):
        d, ok = self.design(a_DOT_sv="module a; endmodule"), {"status": "pass", "answer": "Fine."}
        number = lambda **n: {**ok, "numbers": [{"name": "Area", "value": 3, **n}]}         # noqa: E731
        for bad, why in ((None, "dict"), ({}, "status"), ({"status": "pass"}, "answer"), (number(), "source"), (number(source="measured"), "source"), (number(source="estimated"), "basis"),
                         (number(source="counted", value=None), "Leave out"), ({**ok, "speed": 1}, "not a field"), ({**ok, "messages": [{"level": "bad", "text": "x"}]}, "level"),
                         ({**ok, "views": [{"title": "x", "href": "https://example.com"}]}, "href"), ({**ok, "views": [{"title": "x", "href": "//example.com"}]}, "href"),
                         ({**ok, "outputs": [{"file": "../a", "about": "x"}]}, "job.out"), ({**ok, "tables": [{"title": "x", "columns": ["a"], "rows": [[1, 2]], "source": "counted"}]}, "rows")):
            with self.assertRaisesRegex(ValueError, why):
                stages.held_to(bad, d, self.tmp)
        got = stages.held_to({**ok, "messages": [{"level": "error", "text": "x", "file": str(d.path / "a.sv"), "line": 1}, {"level": "info", "text": "y", "file": "/elsewhere/b.sv"}]}, d, self.tmp)
        self.assertEqual([(m["file"], m["inside"]) for m in got["messages"]], [("a.sv", True), ("/elsewhere/b.sv", False)])

    def test_a_result_is_kept_and_goes_out_of_date(self):
        self.stage("(job.out / 'net.txt').write_text('gates'); (job.out / 'secret').write_text('x')\n    return {'status': 'pass', 'answer': str(job.options['n']), 'outputs': [{'file': 'net.txt', 'about': 'gates'}]}")
        self.stage("got, at = job.earlier('tried')\n    return {'status': 'pass', 'answer': (at / 'net.txt').read_text()}", name="next")
        d = self.design(a_DOT_sv="module a; endmodule")
        with self.assertRaisesRegex(Refused, "Run Try first"):
            stages.run("next", d)
        self.assertEqual(stages.run("tried", d, {"n": "3"})["answer"], "3")
        self.assertRaises(Refused, stages.run, "tried", d, {"n": 9})
        self.assertRaises(Refused, stages.run, "tried", d, {"m": 1})
        self.assertEqual(stages.run("next", d)["answer"], "gates")
        self.assertEqual(stages.output(d, "tried", "net.txt").read_text(), "gates")
        for name in ("secret", "result.json", "../tried/net.txt"):
            self.assertRaises(Refused, stages.output, d, "tried", name)
        d = self.design(a_DOT_sv="module a; wire x; endmodule")
        self.assertTrue(stages.kept(d, "tried")["stale"])
        with self.assertRaisesRegex(Refused, "changed since"):
            stages.run("next", d)

    def test_stop_ends_the_tool_and_what_it_started(self):
        mark = self.tmp / "still"
        self.stage(f"job.say('Sleeping')\n    job.call(['/bin/sh', '-c', '(sleep 2; touch {mark}) & sleep 60'])\n    return {{'status': 'pass', 'answer': 'x'}}")
        d = self.design(a_DOT_sv="module a; endmodule")
        job = stages.start("tried", d)
        while stages.look(job)["said"] != "Sleeping":
            time.sleep(0.02)
        self.assertRaises(Refused, stages.start, "tried", d)
        time.sleep(0.3)
        stages.stop(job)
        ends = time.monotonic() + 10
        while stages.look(job)["state"] == "running" and time.monotonic() < ends:
            time.sleep(0.05)
        self.assertEqual(stages.look(job)["state"], "stopped")
        time.sleep(2.2)
        self.assertFalse(mark.exists())
        self.assertIsNone(stages.kept(d, "tried"))
        self.assertEqual([p.name for p in stages.place(d, "x").parent.iterdir() if p.is_dir()], [])

    def test_a_tool_that_takes_too_long(self):
        self.stage("code, said = job.call(['/bin/sh', '-c', 'echo began; sleep 60'], seconds=0.5)\n    return {'status': 'fail', 'answer': f'{code} {said}'}")
        self.assertEqual(stages.run("tried", self.design(a_DOT_sv="module a; endmodule"))["answer"], "None began\n")


class Server(Case):
    """The page's calls through the real server: who may make them, and what they can reach."""
    def setUp(self):
        super().setUp()
        import server
        self.httpd, self.key = server.make(0)
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        self.addCleanup(lambda: (self.httpd.shutdown(), self.httpd.server_close()))
        self.origin = f"http://127.0.0.1:{self.httpd.server_port}"

    def ask(self, path, body=None, **headers):
        req = urllib.request.Request(f"http://127.0.0.1:{self.httpd.server_port}{path}", None if body is None else json.dumps(body).encode(), headers)
        try:
            with urllib.request.urlopen(req, timeout=60) as r:
                return r.status, r.read()
        except urllib.error.HTTPError as err:
            with err:
                return err.code, err.read()

    def test_who_may_call(self):
        f, good = folder.create(self.tmp / "mine"), {"X-Explorer-Key": self.key}
        body = {"design": f.key, "file": "counter.sv", "text": "gone", "was": f.read("counter.sv")["hash"]}
        for name in api.API:
            self.assertEqual(self.ask("/chip/api/" + name, body)[0], 403, name)
            self.assertEqual(self.ask("/chip/api/" + name, body, Origin="https://example.com", **good)[0], 403, name)
            self.assertEqual(self.ask("/chip/api/" + name, body, Host="evil.example", **good)[0], 403, name)
            self.assertEqual(self.ask("/chip/api/" + name)[0], 403, name)
        self.assertIn("module counter", (f.path / "counter.sv").read_text())
        for name in ("save", "create", "add", "forget", "start", "stop"):                     # these write or run: not even with the key, unless one of our pages asks
            self.assertEqual(self.ask("/chip/api/" + name, body, **good)[0], 403, name)
            self.assertEqual(self.ask("/chip/api/" + name, body, Origin=self.origin, **{"Sec-Fetch-Site": "cross-site"}, **good)[0], 403, name)
        self.assertIn("module counter", (f.path / "counter.sv").read_text())
        code, got = self.ask("/chip/api/save", body, Origin=self.origin, **good)
        self.assertEqual((code, json.loads(got)["saved"], (f.path / "counter.sv").read_text()), (200, True, "gone"))

    def test_what_they_reach(self):
        f, good = self.design(a_DOT_sv="module a; endmodule"), {"X-Explorer-Key": self.key, "Origin": self.origin}
        self.assertEqual(self.ask("/chip/api/open", {"design": f.key}, **good)[0], 422)       # not on the list
        folder.add(f.path)
        self.assertEqual(self.ask("/chip/api/open", {"design": f.key}, **good)[0], 200)
        for name, body in (("read", {"file": "../x.sv"}), ("read", {"file": 3}), ("save", {"file": "a.sv", "text": 3, "was": None}), ("output", {"stage": "../..", "file": "x"}),
                           ("start", {"stage": "check", "options": []}), ("job", {"job": "x"}), ("add", {"path": "/"}), ("add", {"path": "x"})):
            self.assertEqual(self.ask("/chip/api/" + name, {"design": f.key, **body}, **good)[0], 422, (name, body))
        for stage in ("nothing", "../..", "../chipsuite"):                                    # an answer the page can show, and nothing started
            code, got = self.ask("/chip/api/start", {"design": f.key, "stage": stage}, **good)
            self.assertEqual((code, sorted(json.loads(got))), (200, ["ask", "refused"]), stage)
            self.assertTrue(json.loads(got)["refused"], stage)
        for path in ("/chip/stages/check/stage.py", "/chip/stages/../chipsuite/api.py", "/chip/stages/..%2fx/view.js", "/chip/stages/check/view.js"):
            self.assertEqual(self.ask(path)[0], 404, path)
        for page in ("/chip/", "/chip/abacus.html", "/chip/suite.js"):
            self.assertEqual(self.ask(page)[0], 200, page)


@unittest.skipUnless(HERE, "Needs Verilator 5.")
class Check(Case):
    def test_the_planted_error_is_at_its_line(self):
        r = stages.run("check", folder.Folder(PLANTED / "thermostat"))
        m = r["messages"][0]
        self.assertEqual((r["status"], len(r["messages"]), m["level"], m["file"], m["line"], m["column"]), ("fail", 1, "error", "thermostat.sv", 13, 20))
        self.assertIn("heta", m["text"])

    def test_good_designs_pass(self):
        self.assertEqual(stages.run("check", folder.Folder(folder.SHIPPED[0]))["answer"], "No errors and no warnings.")
        self.assertEqual(stages.run("check", folder.create(self.tmp / "new"))["answer"], "No errors and no warnings.")
        self.assertEqual(stages.run("check", folder.Folder(folder.SHIPPED[1]))["status"], "pass")

    def test_a_testbench_is_checked_too(self):
        f = self.design(a_DOT_sv="module a(input clk); wire unused; endmodule", a_tb_DOT_sv="module a_tb;\n reg clk = 0;\n a dut(.clk(clk), .nope(clk));\nendmodule")
        r = stages.run("check", f)
        self.assertIn(("error", "a_tb.sv", 3), [(m["level"], m["file"], m["line"]) for m in r["messages"]])
        self.assertEqual(r["status"], "fail")

    def test_the_command(self):
        go = lambda *a: subprocess.run([sys.executable, str(ROOT / "explorer.py"), "chip", *a], capture_output=True, text=True, timeout=120)     # noqa: E731
        got = go("check", str(PLANTED / "thermostat"))
        self.assertEqual(got.returncode, 1)
        self.assertIn("thermostat.sv:13:20: error: Can't find definition of variable: 'heta'", got.stdout)
        got = go("check", "fifo", "--json")
        self.assertEqual((got.returncode, json.loads(got.stdout)["status"]), (0, "pass"))
        got = go("check", "/nowhere", "--json")
        self.assertEqual((got.returncode, "error" in json.loads(got.stdout)), (2, True))
        self.assertIn("GRID=16", go("show", "GRID=16").stdout)                                # the accelerator's own commands go on as before


@unittest.skipUnless(HERE and shutil.which("c++"), "Needs Verilator 5 and a C++ compiler.")
class Simulate(Case):
    def test_the_planted_failure_has_its_line_and_cycle(self):
        r = stages.run("simulate", folder.Folder(PLANTED / "arbiter"))
        errors = [m for m in r["messages"] if m["level"] == "error"]
        # worked out by hand: edges at 5, 15, 25 ns and so on; side 1 is served at 35 and again at 45, which the check at 50 sees, before edge number 5
        self.assertEqual((r["status"], len(errors), errors[0]["file"], errors[0]["line"], errors[0]["cycle"]), ("fail", 4, "test_arbiter.sv", 19, 5))
        self.assertEqual(r["answer"], "Failed in cycle 5, at test_arbiter.sv:19: 10 was served again while both asked (4 failures in all)")
        self.assertEqual([m["cycle"] for m in errors], [5, 6, 7, 8])                          # the last one after the last edge
        self.assertEqual((r["printed"], r["caveats"], {n["name"]: n["value"] for n in r["numbers"]}), ("done", [], {"Cycles recorded": 9, "Checks written": 2, "Failures": 4}))
        explain, view = verilator.rtl("explain"), verilator.rtl("view")
        note = explain.kept(r["data"]["recording"])
        seen = view.overview(note)
        self.assertEqual([(c["line"], c["cycle"]) for c in seen["code"]], [(19, 5), (19, 6), (19, 7), (19, 8)])
        self.assertEqual(seen["units"][0]["signals"], ["dut.rst_n", "dut.ask", "dut.grant"])
        self.assertEqual(view.longest(note, pc=0)["start"], 5)
        self.assertEqual(view.signals(note, ["dut.grant"], 0, note["cycles"])["signals"]["dut.grant"]["changes"], [[0, 0], [3, 1], [4, 2]])
        self.assertEqual(explain.record_of(note)["causes"], [])

    def test_a_pass_and_a_testbench_that_checks_nothing(self):
        r = stages.run("simulate", folder.Folder(folder.SHIPPED[0]))
        self.assertEqual((r["status"], r["messages"], r["printed"]), ("pass", [], "500 words went through"))
        f = self.design(a_DOT_sv="module a(input clk, output reg [3:0] n = 0); always @(posedge clk) n <= n + 1; endmodule",
                        a_tb_DOT_sv="module a_tb; reg clk = 0; wire [3:0] n; a dut(clk, n); always #1 clk = ~clk; reg [7:0] m[2]; initial begin $readmemh(\"m.hex\", m); $display(\"%h\", m[1]); #20 $finish; end endmodule", m_DOT_hex="0a 0b")
        r = stages.run("simulate", f)
        self.assertEqual((r["status"], r["printed"]), ("unknown", "0b"))
        self.assertIn("checks nothing", r["answer"])

    def test_one_that_never_ends(self):
        f = self.design(a_DOT_sv="module a(input clk); endmodule", a_tb_DOT_sv="module a_tb; reg clk = 0; a dut(clk); always #1 clk = ~clk; always @(posedge clk) assert (1); endmodule")
        r = stages.run("simulate", f, {"seconds": 1})
        self.assertEqual(r["status"], "fail")
        self.assertIn("hadn't reached $finish after 1 s", r["answer"])

    def test_no_testbench_is_refused_in_words(self):
        with self.assertRaisesRegex(Refused, "no testbench"):
            stages.run("simulate", folder.Folder(PLANTED / "thermostat"))


class Reports(unittest.TestCase):
    def test_a_failure_is_told_once_with_its_path_and_a_stop_is_one_too(self):
        read = stages.find("simulate").module.read
        got, printed = read("\x1f@50\nhello\n[50] %Error: a_tb.sv:19: Assertion failed in top.a_tb: 10 again\n\x1f!50 /d/a_tb.sv:19\n[60] %Warning: a_tb.sv:3: odd\n\x1f!60 /d/a_tb.sv:20\n- /d/a_tb.sv:22: Verilog $finish\n")
        self.assertEqual([(m["level"], m["file"], m["line"], m["text"]) for m in got],
                         [("error", "/d/a_tb.sv", 19, "10 again"), ("warning", "a_tb.sv", 3, "odd"), ("error", "/d/a_tb.sv", 20, "$stop")])
        self.assertEqual(printed, "hello")


class Waves(Case):
    def test_values_are_those_before_the_edge(self):
        (self.tmp / "tb.v").write_text("one\ntwo\n")
        (self.tmp / "x.vcd").write_text("$timescale 1ns $end\n$scope module tb $end\n$var wire 1 ! clk $end\n$var wire 1 ! clk_again $end\n$var wire 40 # n [39:0] $end\n$var wire 1 # same $end\n$var real 64 % r $end\n$upscope $end\n$enddefinitions $end\n"
                                        "#0\n0!\nb0 #\n#5\n1!\nb1 #\n#10\n0!\n#15\n1!\nb" + f"{2 ** 37 + 2:b}" + " #\n#20\n0!\n#25\n1!\n")
        reports = [{"level": "info", "time": 0, "file": str(self.tmp / "tb.v"), "line": 1, "text": "a"}, {"level": "error", "time": 15, "file": str(self.tmp / "tb.v"), "line": 2, "text": "b"}, {"level": "info", "time": 27, "file": str(self.tmp / "tb.v"), "line": 2, "text": "c"}]
        note = verilator.rtl("waves").keep(self.tmp / "x.vcd", self.tmp / "tb.v", "T", reports, lambda: f"cycle {reports[1]['cycle']}", ["tb.clk"], ["tb.n"], "tb.")
        got = verilator.rtl("view").signals(note, ["n", "same"], 0, note["cycles"])["signals"]
        self.assertEqual(got["n"]["changes"], [[0, 0], [1, 1], [2, 2 ** 37 + 2]])
        self.assertEqual((got["same"]["changes"], note["says"], note["cycles"], note["show"], reports[2]["cycle"], note["left_out"]), (got["n"]["changes"], "cycle 1", 4, ["n"], 3, 0))


if __name__ == "__main__":
    unittest.main()
