"""Layout checks: a clean layout passes, and each fault planted in one is found, named and placed. Needs KLayout's Python package, OpenROAD, Yosys and sky130hd. About three minutes.

    python3 chip/stages/layout_check/tests/test_checks.py
"""
import importlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parents[2]), str(HERE.parents[1] / "layout/tests")]
TMP = tempfile.mkdtemp(prefix="layout-check-test-")
os.environ["KERNEL_EXPLORER_HOME"] = TMP + "/home"                      # never the user's own designs and results
import designs  # noqa: E402
from chipsuite import folder, stages  # noqa: E402

READY = all(t.path for s in ("gates", "layout", "layout_check") for t in stages.find(s).tools())
PYTHON = stages.OWN / "klayout/bin/python"


def tearDownModule():
    shutil.rmtree(TMP, ignore_errors=True)


class Words(unittest.TestCase):
    def test_rules_in_plain_words(self):
        stages.find("layout_check")
        plain = importlib.import_module("chip_stage_layout_check.words").plain
        for rule, about, want in (("m3.6", "m3.6 : min. m3 area : 0.24um²", "A piece of met3 is too small: its area is less than 0.24 µm². It could come loose while the chip is made"),
                                  ("m1.2", "m1.2 : min. m1 spacing : 0.14um", "Two pieces of met1 are closer than 0.14 µm, and could touch"),
                                  ("m2.3ab", "m2.3ab : min. 3um.m2 spacing m2 : 0.28um", "Wide metal needs more room: met2 is closer than 0.28 µm to a piece of met2 that is 3 µm wide or more"),
                                  ("via.4a", "via.4a : min. m1 enclosure of 0.15um via : 0.055um", "met1 doesn't reach 0.055 µm past the via between met1 and met2 on every side"),
                                  ("M4.AUX.3", "M4.AUX.3 : M4 may not bend", "M4 may only run straight, and this piece has a bend")):
            self.assertEqual(plain(rule, about), (want, True))
        self.assertEqual(plain("x", "x : something new : 3um"), ("The rule says: something new : 3um", False))


@unittest.skipUnless(READY, "Needs KLayout's Python package, OpenROAD, Yosys and sky130hd.")
class Checks(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.design = folder.add(designs.counter(Path(TMP).resolve()))
        for s in ("gates", "layout"):
            stages.run(s, cls.design)
        cls.clean = stages.run("layout_check", cls.design)
        cls.home = next(Path(TMP, "home/chip/results").glob("counter-*"))
        cls.layout = cls.home / "layout"
        cls.gds = Path(TMP) / "clean.gds"
        shutil.copy(cls.home / "layout_check/route.gds", cls.gds)

    def again(self, what=None, **files):
        """The checks once more, with a fault in the layout file or in one of the layout's text files, which are put back afterwards."""
        was = {f: (self.layout / f).read_text() for f in files}
        try:
            if what:
                subprocess.run([str(PYTHON), str(HERE / "plant.py"), what, str(self.gds), str(self.layout / "route.gds")], check=True, timeout=120)
            for f, change in files.items():
                new = change(was[f])
                self.assertNotEqual(new, was[f], "nothing was planted")
                (self.layout / f).write_text(new)
            return stages.run("layout_check", self.design)
        finally:
            for f, text in was.items():
                (self.layout / f).write_text(text)
            if what:
                (self.layout / "route.gds").unlink()

    def test_a_clean_layout_passes_and_says_what_was_left_out(self):
        r = self.clean
        self.assertEqual((r["status"], r["messages"]), ("pass", []), r["answer"])
        self.assertIn("The transistor layers weren't checked", r["answer"])
        self.assertIn("no sign-off", r["proves_not"])
        self.assertGreater(next(n["value"] for n in r["numbers"] if n["name"] == "Rules checked"), 100)
        self.assertTrue(r["data"]["wiring"]["match"])
        self.assertGreater(r["data"]["logic"]["compared"], 10)

    def test_wires_too_thin_and_pieces_too_small(self):
        for what, rule, box, words in (("thin", "m1.1", [2, 2, 2.1, 3], "met1 is narrower than 0.14 µm"), ("small", "m2.6", [2, 2, 2.2, 2.2], "A piece of met2 is too small")):
            r = self.again(what)
            self.assertEqual(r["status"], "fail")
            at = [m for m in r["data"]["marks"] if m["rule"] == rule]
            self.assertEqual(len(at), 1, r["data"]["by_rule"])
            self.assertIn(words, at[0]["text"])
            self.assertTrue(all(abs(a - b) < 0.2 for a, b in zip(at[0]["box"], box)), at)

    def test_a_cut_wire_and_a_short(self):
        for what in ("cut", "short"):
            r = self.again(what)
            self.assertEqual(r["status"], "fail")
            self.assertFalse(r["data"]["wiring"]["match"])
            self.assertRegex(r["answer"], "the wiring isn't the netlist's circuit")
            self.assertTrue(any(m["rule"] in ("CELL", "WIRE") and m["box"] for m in r["data"]["marks"]))

    def test_a_wrong_cell_in_the_netlist_is_named(self):
        r = self.again(**{"route.cdl": lambda s: re.sub(r"(X_\d+_ .*)nor2_1$", r"\1nand2_1", s, count=1, flags=re.M)})
        self.assertEqual(r["status"], "fail")
        name = re.search(r"^X(_\d+_) .*nor2_1$", (self.layout / "route.cdl").read_text(), re.M)[1]
        self.assertRegex(" ".join(m["text"] for m in r["messages"]), rf"{name}.* nor2_1")

    def test_a_layout_step_that_changed_the_logic(self):
        r = self.again(**{"route.v": lambda s: s.replace("sky130_fd_sc_hd__nor2_1 ", "sky130_fd_sc_hd__nand2_1 ", 1)})
        self.assertEqual((r["status"], r["messages"][0]["code"]), ("fail", "LOGIC"))
        self.assertTrue(r["data"]["logic"]["open"])

    def test_inputs_that_do_the_same_may_be_swapped_and_no_others(self):
        """OpenROAD swaps the A and B of an AND when that is faster. In an a21oi, !((A1 & A2) | B1), A1 and A2 may be swapped, and A1 and B1 may not."""
        cell = r"(sky130_fd_sc_hd__(?:a21oi|a21o|o21a|o21ai|a21boi)_\d+ [^;]*?\.)A1(\([^)]*\)[^;]*?\.)%s(\()"
        swap = lambda other: lambda s: re.sub(cell % other, rf"\1{other}\2A1\3", s, count=1)                                     # noqa: E731
        self.assertEqual(self.again(**{"route.v": swap("A2")})["data"]["logic"]["status"], "pass")
        self.assertEqual(self.again(**{"route.v": swap("B1")})["data"]["logic"]["status"], "fail")

    def test_the_routers_patches_reach_the_layout_file(self):
        """OpenROAD adds a patch to a piece of metal that would be too small, and loses it when wires are extracted. A DEF written after that breaks the rule for the least area (m1.6 to m4.4)
        without a word from OpenROAD. So the DEF is written before, and this is what it would be without the patches."""
        d = folder.add(designs.core(Path(TMP).resolve()))
        for s in ("gates", "layout"):
            stages.run(s, d)
        self.assertEqual(stages.run("layout_check", d)["status"], "pass")
        file = next(Path(TMP, "home/chip/results").glob("core-*")) / "layout/route.def"
        text, n = re.subn(r"\s*NEW \w+ \( -?\d+ -?\d+ \) RECT \([^)]*\)", "", file.read_text())
        self.assertGreater(n, 0)
        file.write_text(text)
        r = stages.run("layout_check", d)
        self.assertEqual(set(r["data"]["by_rule"]), {"m3.6"})
        self.assertIn("A piece of met3 is too small: its area is less than 0.24 µm²", r["messages"][0]["text"])

    def test_answers_longer_than_a_tool_may_print(self):
        """A layout of 3,000 cells made the list of what each port reaches so long that it was cut, and the checks broke on it."""
        was, stages.MOST_SAID = stages.MOST_SAID, 1000
        try:
            r = stages.run("layout_check", self.design)
        finally:
            stages.MOST_SAID = was
        self.assertEqual((r["status"], r["data"]["wiring"]["ports"]), ("pass", self.clean["data"]["wiring"]["ports"]), r["answer"])

    def test_names_that_differ_in_case_and_a_design_without_a_clock(self):
        d = folder.add(designs.ripple(Path(TMP).resolve()))
        for s in ("gates", "layout"):
            stages.run(s, d)
        r = stages.run("layout_check", d)
        self.assertEqual((r["status"], r["messages"]), ("pass", []), r["answer"])

    def test_the_drawing_is_the_layout_file(self):
        """Every wire, via, patch, pin and strap as geometry.py reads them from the DEF, against KLayout's reading of the same: no area may differ on any metal."""
        geometry = importlib.import_module("chip_stage_layout.geometry")
        p = importlib.import_module("chip_stage_layout.process").Process("sky130hd")
        d = geometry.read(self.layout / "route.def", geometry.lef(p.path(p.kit.tech), p.path(p.kit.cells)))
        boxes = {f"met{i}": [] for i in range(1, 6)}
        for _, layer, *b in [*d.wires, *d.power, *((q[0], q[3], *q[4:]) for q in d.pins)]:
            boxes.get(layer, []).append(b)
        for _, via, x, y in d.vias:
            for layer, shapes in d.via_shapes[via].items():
                boxes.get(layer, []).extend([x + b[0], y + b[1], x + b[2], y + b[3]] for b in shapes)
        file = Path(TMP) / "boxes.json"
        file.write_text(json.dumps(boxes))
        got = json.loads(subprocess.run([str(PYTHON), str(HERE / "plant.py"), "xor", str(self.gds), str(file)], capture_output=True, text=True, check=True, timeout=120).stdout)
        self.assertGreater(got["met1"][1], 100)
        for layer, (differs, _) in got.items():
            self.assertLess(differs, 0.001, f"{layer}: {got}")


if __name__ == "__main__":
    unittest.main()
