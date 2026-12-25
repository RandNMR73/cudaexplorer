"""The Layout stage on small designs with a known answer. Needs OpenROAD, Yosys and sky130hd. About five minutes.

    python3 chip/stages/layout/tests/test_layout.py
"""
import csv
import importlib
import json
import os
import re
import shutil
import sys
import tempfile
import threading
import time
import unittest
from collections import Counter
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parents[2]), str(HERE)]
TMP = tempfile.mkdtemp(prefix="layout-test-")
os.environ["KERNEL_EXPLORER_HOME"] = TMP + "/home"                      # never the user's own designs and results
import designs  # noqa: E402
from chipsuite import Refused, folder, stages  # noqa: E402

READY = all(t.path for s in ("gates", "layout") for t in stages.find(s).tools())


def tearDownModule():
    shutil.rmtree(TMP, ignore_errors=True)


def part(name):
    stages.find("layout")
    return importlib.import_module(f"chip_stage_layout.{name}")


def kept(at, stage="layout") -> Path:
    """The folder with the files of a design's last run."""
    return next(p for p in Path(TMP, "home/chip/results").glob(f"{Path(at).name}-*/{stage}"))


class Reading(unittest.TestCase):
    """What needs no tool."""

    def test_a_cell_turned_in_each_way_covers_its_own_place(self):
        turned = part("geometry").turned
        self.assertEqual([turned((0, 0, 3, 1), 10, 10, t) for t in range(8)],
                         [(10, 10, 13, 11), (7, 9, 10, 10), (10, 7, 11, 10), (9, 10, 10, 13), (7, 10, 10, 11), (10, 9, 13, 10), (10, 10, 11, 13), (9, 7, 10, 10)])

    def test_the_routers_report_becomes_places(self):
        text = "violation type: Short\n\tsrcs: net:a net:b\n\tbbox = (1.5, 2) - (1.7, 2.4) on Layer met2\n"
        self.assertEqual(part("findings").marks(text), [{"rule": "Short", "text": "Two different wires touch on met2: a, b", "layer": "met2", "box": [1.5, 2.0, 1.7, 2.4]}])

    def test_reasons(self):
        why = part("findings").why_failed
        self.assertIn("don't fit", why("placing the cells", "[ERROR GPL-0302] Use a higher -density")[0])
        self.assertIn("wires don't fit", why("routing", "[ERROR GRT-0116] Global routing finished with overflow.")[0])


@unittest.skipUnless(READY, "Needs OpenROAD, Yosys and sky130hd.")
class Layout(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.at = {}
        for make in (designs.counter, designs.core):
            at = make(Path(TMP).resolve())
            cls.at[at.name] = folder.add(at)
            stages.run("gates", cls.at[at.name])
        cls.counter, cls.core = (stages.run("layout", cls.at[n]) for n in ("counter", "core"))

    def cells(self, name):
        return list(csv.DictReader(open(kept(name) / "cells.csv")))

    def test_a_counter_is_laid_out(self):
        r = self.counter
        self.assertEqual(r["status"], "pass", r["answer"])
        n = {x["name"]: x for x in r["numbers"]}
        self.assertEqual(n["Faults the router reports"]["value"], 0)
        self.assertIn("sky130hd", n["Outline"]["basis"])
        self.assertIn("OpenROAD", n["Outline"]["basis"])
        self.assertIn("typical, 25 °C", n["Slack at the clock asked for"]["basis"])
        for f in ("route.def", "route.v", "route.spef", "route.sdc", "route.odb", "run.json", "view.json", "cells.csv", "nets.csv"):
            self.assertTrue((kept("counter") / f).stat().st_size, f)

    def test_every_gate_is_placed_and_the_rest_says_why_it_is_there(self):
        for name in ("counter", "core"):
            gates = json.loads((kept(name, "gates") / "gates.json").read_text())["modules"]
            count = lambda m: sum(count(c["type"]) if c["type"] in gates else 1 for c in gates[m]["cells"].values())             # noqa: E731,B023
            cells = self.cells(name)
            gone = json.loads((kept(name) / "added.json").read_text())["removed"]                                                       # buffers that placement could do without
            self.assertTrue(all("buf" in cell for cell, _ in gone.values()), gone)
            self.assertEqual(sum(not c["added_because"] for c in cells) + len(gone), count(name))
            self.assertTrue(all(c["line"] or c["added_because"] or c["register_or_lines"] for c in cells), "a cell without a line or a reason")

    def test_cells_are_followed_to_their_block_and_line(self):
        cells = self.cells("core")
        by = Counter(c["block"] for c in cells)
        self.assertEqual(set(by), {"", "u_left", "u_right", "u_add"})
        flops = {c["register_or_lines"]: c for c in cells if "dfxtp" in c["cell"]}
        self.assertEqual(sum(re.fullmatch(r"turns\[\d\]", x) is not None for x in flops), 8)
        self.assertEqual((flops["turns[3]"]["file"], flops["turns[3]"]["block"]), ("core.sv", ""))
        self.assertEqual((flops["sum[5]"]["file"], flops["sum[5]"]["block"]), ("parts.sv", "u_add"))

    def test_cells_stand_in_the_outline_and_none_overlap(self):
        v = json.loads((kept("core") / "view.json").read_text())
        for step in ("place", "clock", "route"):
            d = json.loads((kept("core") / f"draw.{step}.json").read_text())
            rows = {}
            for flat, k, first in ((d["cells"], 5, 1), (d["idle"], 4, 0)):
                for i in range(0, len(flat), k):
                    m, x, y, _ = flat[i + first:i + first + 4]
                    self.assertTrue(v["die"][0] <= x and x + v["masters"][m][1] <= v["die"][2])
                    rows.setdefault(y, []).append((x, x + v["masters"][m][1]))
            for row in rows.values():
                row.sort()
                self.assertTrue(all(a[1] <= b[0] for a, b in zip(row, row[1:])), f"cells overlap after {step}")

    def test_maps_are_parts_of_a_whole(self):
        m = json.loads((kept("core") / "view.json").read_text())["map"]
        self.assertEqual(len(m["density"]), m["nx"] * m["ny"])
        for values in (*m["steps"].values(), m["wires"], *m["layers"].values()):
            self.assertTrue(all(v is None or 0 <= v <= 1.3 for v in values), max(v or 0 for v in values))
        got = sum(m["density"]) * m["w"] * m["h"] / 1e6
        want = sum(float(c["area_um2"]) for c in self.cells("core"))
        self.assertAlmostEqual(got / want, 1, delta=0.02)

    def test_the_same_again_is_not_run_again(self):
        before = stages.run("layout", self.at["counter"])["data"]["run"]          # the tests run in any order, and one of them asks for another clock
        again = stages.run("layout", self.at["counter"])
        self.assertTrue(again["data"]["run"]["reused"])
        self.assertEqual(again["data"]["run"]["identity"], before["identity"])
        self.assertEqual(again["data"]["run"]["facts"], before["facts"])

    def test_the_run_has_what_other_stages_read(self):
        record = json.loads((kept("counter") / "run.json").read_text())
        for field in ("process", "corner", "tool", "top", "files", "identity", "rc_rules", "steps"):
            self.assertIn(field, record)

    def test_stopping_a_stage_stops_the_layout_it_started(self):
        """Another stage asks for the layout with routed(job). When that job is stopped, nothing may go on in the background."""
        d = folder.add(designs.make(Path(TMP).resolve() / "halted", {"counter.sv": designs.COUNTER}, top="counter", clock="clk", period_ns=2))
        stages.run("gates", d)
        job = stages.Job(stages.find("layout"), d, Path(TMP), {})
        ended = []

        def ask():
            try:
                stages.find("layout").module.routed(job)
            except stages.Stopped:
                ended.append("stopped")
        t = threading.Thread(target=ask)
        t.start()
        until = time.monotonic() + 60
        while time.monotonic() < until and "(step" not in job.said:
            time.sleep(0.05)
        self.assertIn("(step", job.said)
        job.stopped = True
        t.join(20)
        self.assertEqual(ended, ["stopped"])
        self.assertFalse(stages.kept(d, "layout"), "the layout was finished all the same")

    def test_what_cannot_fit_says_so(self):
        got = stages.run("layout", self.at["core"], {"utilisation": 100})
        self.assertEqual(got["status"], "fail")
        self.assertRegex(got["answer"], r"^No layout\. The cells don't fit.*Lower utilisation")
        self.assertTrue(got["messages"][0]["text"])
        stages.run("layout", self.at["core"])                           # the next test finds the good one again

    def test_a_clock_that_is_too_fast_is_a_warning_with_the_time_missing(self):
        got = stages.run("layout", self.at["counter"], {"period_ns": 0.5})
        self.assertRegex(" ".join(m["text"] for m in got["messages"]), r"at 0\.5 ns the slowest path is [\d.]+ ns late")
        stages.run("layout", self.at["counter"])

    def test_asap7_is_in_its_own_units(self):
        """Its wire values are in fF and ps. Read as pF, they made a counter 34 ns late and too large for its own floorplan."""
        d = folder.add(designs.seven(Path(TMP).resolve()))
        stages.run("gates", d, {"process": "asap7"})
        got = stages.run("layout", d)
        self.assertEqual(got["status"], "pass", got["answer"])
        n = {x["name"]: x for x in got["numbers"]}
        self.assertIn("nobody makes", n["Outline"]["basis"])
        self.assertLess(n["Area of the cells"]["value"], 20)
        self.assertTrue(-0.1 < n["Slack at the clock asked for"]["value"] < 0.3)

    def test_the_accelerators_grid(self):
        """Repairing its timing leaves a net for a constant with nothing on it, which the router refused."""
        d = folder.add(designs.grid(Path(TMP).resolve()))
        stages.run("gates", d)
        got = stages.run("layout", d)
        self.assertIn(got["status"], ("pass", "warn"), got["answer"])
        n = {x["name"]: x["value"] for x in got["numbers"]}
        self.assertEqual(n["Faults the router reports"], 0)
        self.assertGreater(n["Cells placed"], 2000)

    def test_the_layout_is_the_same_with_any_number_of_threads(self):
        d, made = folder.add(designs.make(Path(TMP).resolve() / "threads", {"core.sv": designs.CORE, "parts.sv": designs.PARTS}, top="core", clock="clk", reset="rst", period_ns=6)), []
        stages.run("gates", d)
        for n in (1, part("run").THREADS):
            with mock.patch.object(part("run"), "THREADS", n):
                got = stages.run("layout", d)
            self.assertEqual((got["data"]["run"]["threads"], got["data"]["run"]["reused"]), (n, False))
            made.append([(kept(d.path) / f).read_text() for f in ("route.def", "route.v", "route.spef")])
            shutil.rmtree(kept(d.path))                                   # or the second would be a copy of the first
        for one, more in zip(*made):
            self.assertEqual([x for x in one.splitlines() if "DATE" not in x], [x for x in more.splitlines() if "DATE" not in x])

    def test_a_clock_without_a_period_is_asked_for(self):
        at = designs.make(Path(TMP).resolve() / "noperiod", {"counter.sv": designs.COUNTER}, top="counter", clock="clk")
        d = folder.add(at)
        stages.run("gates", d)
        with self.assertRaisesRegex(Refused, "Which clock period.*period_ns"):
            stages.run("layout", d)


if __name__ == "__main__":
    unittest.main()
