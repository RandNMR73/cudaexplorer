"""Gates, checked against what it didn't make itself: areas worked out by hand from the library's text, Yosys's own `stat` and a second flow, a proof by Yosys's solver, and the
gates simulated in Icarus with the process's own cell models beside the source in Verilator. And: every planted mistake is found, at its line.

    python3 chip/stages/gates/tests/test_gates.py          about a minute. Needs Yosys and the processes; the simulations also Icarus and Verilator
"""
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[3]
sys.path[:0] = [str(ROOT / "chip"), str(HERE)]
import designs  # noqa: E402
from chipsuite import Refused, folder, stages, verilator  # noqa: E402

GATES = stages.find("gates")
GATES.tools()
cells = sys.modules["chip_stage_gates.cells"]
YOSYS, ICARUS, VERILATOR = shutil.which("yosys"), shutil.which("iverilog"), verilator.tool().path
HD, A7 = cells.folder("sky130hd"), cells.folder("asap7")


class Case(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="gates-test-")).resolve()
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        env = mock.patch.dict(os.environ, {"KERNEL_EXPLORER_HOME": str(self.tmp / "home")})
        env.start()
        self.addCleanup(env.stop)

    def design(self, text, name="design", **settings):
        at = self.tmp / name
        at.mkdir(exist_ok=True)
        (at / "a.sv").write_text(text)
        (at / "chip.json").write_text(json.dumps({"files": ["a.sv"], **settings}))
        return folder.Folder(at)

    def gates(self, text, options=None, name="design", **settings):
        d = text if isinstance(text, folder.Folder) else self.design(text, name, **settings)
        got = stages.run("gates", d, options or {})
        self.out = stages.place(d, "gates")
        return got

    def number(self, got, name):
        return next(n["value"] for n in got["numbers"] if n["name"] == name)

    def table(self, got, title):
        return next(t for t in got["tables"] if t["title"].startswith(title))

    def said(self, got, code):
        return [m for m in got["messages"] if m.get("code") == code]


def area_in(file, cell) -> float:
    """A cell's area by looking for its text, not with cells.py."""
    text = Path(file).read_text()
    return float(re.search(r"area\s*:\s*([\d.]+)", text[re.search(rf'cell\s*\(\s*"?{cell}"?\s*\)', text).end():])[1])


@unittest.skipUnless(YOSYS and HD, "Needs Yosys and sky130hd.")
class ByHand(Case):
    def lib(self):
        return next((HD / "lib").glob("sky130_fd_sc_hd__tt_025C_1v80.lib"))

    def test_a_register_is_as_many_flip_flops_as_it_has_bits(self):
        got = self.gates(designs.REGISTER, {"aim": "area"})
        one = area_in(self.lib(), "sky130_fd_sc_hd__dfxtp_1")
        self.assertEqual(self.number(got, "Cells"), 16)
        self.assertEqual(self.number(got, "Bits kept in registers"), 16)
        self.assertAlmostEqual(self.number(got, "Area of the cells"), 16 * one, delta=0.06)
        line = self.table(got, "By line")["rows"]
        self.assertEqual([(r[0]["line"], r[2], r[3]) for r in line], [(2, 16, 16)])

    def test_eight_inverters(self):
        got = self.gates(designs.INVERTERS, {"aim": "area"})
        self.assertEqual(self.number(got, "Cells"), 8)
        self.assertAlmostEqual(self.number(got, "Area of the cells"), 8 * area_in(self.lib(), "sky130_fd_sc_hd__inv_1"), delta=0.01)
        self.assertEqual(self.number(got, "Most cells in a row"), 1)

    def test_an_adder_adds(self):
        """All 256 sums, by evaluating the netlist's cells with the functions in the library's text."""
        self.gates(designs.ADDER)
        lib, mod = cells.Library("sky130hd"), json.loads((self.out / "gates.json").read_text())["modules"]["adder"]
        for a in range(16):
            for b in range(16):
                at = {"0": 0, "1": 1}
                for name, value in (("a", a), ("b", b)):
                    at.update({n: value >> k & 1 for k, n in enumerate(mod["ports"][name]["bits"])})
                todo = list(mod["cells"].values())
                while todo:
                    left = []
                    for c in todo:
                        kind, pins = lib.cells[c["type"]], {p: x[0] for p, x in c["connections"].items()}
                        ins = {p: at.get(n) for p, n in pins.items() if kind.pins[p] == "input"}
                        if None in ins.values():
                            left.append(c)
                            continue
                        for p, f in kind.does.items():
                            if p in pins:
                                at[pins[p]] = eval(f.replace("!", "~"), {"__builtins__": {}}, ins) & 1      # the library's own formula, a few letters, & | ^ and brackets
                    self.assertLess(len(left), len(todo))
                    todo = left
                self.assertEqual(sum(at[n] << k for k, n in enumerate(mod["ports"]["y"]["bits"])), a + b, (a, b))

    def test_blocks_add_up(self):
        got = self.gates(designs.BLOCKS, top="two")
        rows = self.table(got, "By block")["rows"]
        self.assertEqual([r[1] for r in rows], [1, 2])                  # one top, two of add_one
        self.assertEqual(rows[0][2], 2 * rows[1][2])
        self.assertAlmostEqual(rows[0][4], 2 * rows[1][4], delta=0.2)
        self.assertEqual(self.number(got, "Bits kept in registers"), 8)
        whole = sum(r[4] for r in self.table(got, "By line")["rows"])
        self.assertAlmostEqual(whole, self.number(got, "Area of the cells"), delta=0.1)
        flat = self.gates(designs.BLOCKS, {"flat": True}, top="two")
        self.assertEqual(len(self.table(flat, "By block")["rows"]), 1)
        self.assertEqual({r[0]["line"] for r in self.table(flat, "By line")["rows"] if isinstance(r[0], dict)}, {3})


@unittest.skipUnless(YOSYS and HD, "Needs Yosys and sky130hd.")
class SecondFlow(Case):
    def yosys(self, *lines):
        got = subprocess.run([YOSYS, "-Q", "-T", "-p", "; ".join(lines)], capture_output=True, text=True, timeout=300, cwd=self.tmp)
        self.assertEqual(got.returncode, 0, got.stdout[-1500:] + got.stderr)
        return got.stdout

    def area(self, said):
        return float(re.findall(r"Chip area for (?:top )?module '\\\w+':\s*([\d.]+)", said)[-1])

    def test_the_sum_is_yosys_own_sum(self):
        got = self.gates(folder.Folder(ROOT / "chip/designs/fifo"))
        lib = next((HD / "lib").glob("*tt_025C_1v80.lib"))
        said = self.yosys(f"read_verilog {self.out / 'gates.v'}", f"stat -liberty {lib}")
        self.assertAlmostEqual(self.area(said), got["data"]["area"], delta=0.01)

    def test_another_flow_lands_near(self):
        """Yosys's plain recipe, on the same source. It isn't the same work, so it needn't give the same area; far off would mean that something was lost."""
        got = self.gates(folder.Folder(ROOT / "chip/designs/fifo"), {"aim": "area"})
        lib = next((HD / "lib").glob("*tt_025C_1v80.lib"))
        said = self.yosys(f"read_verilog -sv {ROOT / 'chip/designs/fifo/fifo.sv'}", "synth -top fifo", f"dfflibmap -liberty {lib}", f"abc -liberty {lib}", "opt_clean", f"stat -liberty {lib}")
        self.assertLess(abs(self.area(said) / got["data"]["area"] - 1), 0.15)


@unittest.skipUnless(YOSYS and HD, "Needs Yosys and sky130hd.")
class Proof(Case):
    def test_the_gates_are_proven(self):
        for text, top in ((designs.BLOCKS, "two"), (designs.ADDER, "adder")):
            got = self.gates(text, {"prove": True}, top=top)
            self.assertEqual((got["status"], {b["status"] for b in got["data"]["proof"]}), ("pass", {"proven"}), got["answer"])
        got = self.gates(folder.Folder(ROOT / "chip/designs/fifo"), {"prove": True})
        self.assertIn("proven to do what the source says", got["answer"])

    def test_beside_a_whole_memory(self):
        got = self.gates(designs.POINTED, {"prove": True})
        self.assertEqual({b["status"] for b in got["data"]["proof"]}, {"proven"}, got["data"]["proof"])
        self.assertTrue(any("addresses past the end" in c for c in got["caveats"]))
        self.assertTrue(any("bits of count: it is always 0" in m["text"] for m in self.said(got, "GONE")), got["messages"])
        got = self.wrong(designs.POINTED, r"__(nand|nor)2_1", lambda m: "__" + {"nand": "nor", "nor": "nand"}[m[1]] + "2_1")
        self.assertNotEqual({b["status"] for b in got["data"]["proof"]}, {"proven"})

    def wrong(self, text, cell, change, **options):
        """The proof of a design in whose finished gates one cell was swapped for another."""
        flow = sys.modules["chip_stage_gates.flow"]
        real, changed = flow.second, []

        def second(job, *more, **named):
            got = real(job, *more, **named)
            f = job.out / "gates.json"
            was = f.read_text()
            f.write_text(re.sub(cell, change, was, count=1))
            changed.append(f.read_text() != was)
            return got
        with mock.patch.object(flow, "second", second):
            got = self.gates(text, {"prove": True, **options})
        self.assertEqual(changed, [True])
        self.assertTrue(self.said(got, "UNPROVEN"))
        return got

    def test_a_wrong_gate_is_not_proven(self):
        got = self.wrong(designs.ADDER, r"sky130_fd_sc_hd__xnor2_(\d)", r"sky130_fd_sc_hd__xor2_\1")
        self.assertNotIn("proven", {b["status"] for b in got["data"]["proof"]})


class Table:
    """The delays of the library's cells, read here in another way than the stage or ABC do it: {(cell, output, input): [(slews, loads, rows)]}, in ns and pF."""

    def __init__(self, file):
        self.arcs, cell, pin, arc, text = {}, None, None, None, re.sub(r"\\\n", " ", Path(file).read_text())
        for m in re.finditer(r'\b(cell|pin)\s*\(\s*"?(\w+)"?\s*\)\s*\{|\b(timing|internal_power)\s*\(|related_pin\s*:\s*"(\w+)"|\bcell_(?:rise|fall)\s*\([^)]*\)\s*\{(.*?)\}', text, re.S):
            if m[1] == "cell":
                cell = m[2]
            elif m[1] == "pin":
                pin = m[2]
            elif m[3] == "internal_power":
                arc = None
            elif m[3]:
                arc = {"pin": None, "tables": []}
                self.arcs.setdefault((cell, pin), []).append(arc)
            elif arc is None:
                continue
            elif m[4]:
                arc["pin"] = m[4]
            else:
                rows = [[float(x) for x in re.findall(r"-?\d[\d.eE+-]*", y)] for y in re.findall(r'"([^"]*)"', m[5])]
                arc["tables"].append((rows[0], rows[1], rows[2:]))

    def delays(self, cell, out, pin, slew, load):
        """Every delay, in ps, from this input to the output, for either edge."""
        return [1000 * self.at(t, slew / 1000, load / 1000) for a in self.arcs[(cell, out)] if a["pin"] == pin for t in a["tables"]]

    @staticmethod
    def at(table, slew, load):
        xs, ys, v = table
        i, j = (max(0, min(len(z) - 2, sum(k <= q for k in z) - 1)) for z, q in ((xs, slew), (ys, load)))
        u, w = (slew - xs[i]) / (xs[i + 1] - xs[i]), (load - ys[j]) / (ys[j + 1] - ys[j])
        return (1 - u) * (1 - w) * v[i][j] + u * (1 - w) * v[i + 1][j] + (1 - u) * w * v[i][j + 1] + u * w * v[i + 1][j + 1]


@unittest.skipUnless(YOSYS and HD, "Needs Yosys and sky130hd.")
class Times(Case):
    def test_every_time_agrees_with_the_library(self):
        """Each cell's output is right between the shortest and the longest delay in the library after its inputs are, for the slew and load that ABC says it has. And so is every step of the paths shown."""
        with mock.patch.object(GATES.module, "keep_only", lambda *_: None):
            got = self.gates(folder.Folder(ROOT / "chip/designs/fifo"))
        table = Table(next((HD / "lib").glob("*tt_025C_1v80.lib")))
        line = re.compile(r"^\s*(\d+) :.*?(sky130\S+)\s+A =.*?D[rf] =\s*([\d.]+).*?S =\s*([\d.]+).*?Cout =\s*([\d.]+)", re.M)
        said = [(int(m[1]), m[2], *(float(m[k]) for k in (3, 4, 5))) for m in line.finditer((self.out / "times.txt").read_text())]
        said.sort()
        rows = [x.split() for x in (self.out / "whole.blif").read_text().splitlines() if x.startswith(".gate")]
        self.assertEqual([r[1] for r in rows], [x[1] for x in said])
        kinds, driver, tested = cells.Library("sky130hd").cells, {}, 0
        for r, x in zip(rows, said):
            pins = dict(p.split("=") for p in r[2:])
            driver.update({n: x for p, n in pins.items() if kinds[r[1]].pins[p] == "output"})
        for r, (_, cell, when, _, load) in zip(rows, said):
            pins = dict(p.split("=") for p in r[2:])
            out = next(p for p in pins if kinds[cell].pins[p] == "output")
            ins = [(p, driver.get(n)) for p, n in pins.items() if p != out]
            if ins and all(d for _, d in ins):                           # not one that a port or register drives: ABC doesn't list the time of those
                each = [[d[2] + t for t in table.delays(cell, out, p, d[3], load)] for p, d in ins]
                self.assertLessEqual(when, 1.03 * max(map(max, each)) + 3, (cell, each))
                self.assertGreaterEqual(when, 0.97 * max(map(min, each)) - 3, (cell, each))
                tested += 1
        self.assertGreater(tested, 40)
        steps = 0
        for p in got["data"]["paths"]:
            for one, two in zip(p["steps"], p["steps"][1:]):              # the rows of ABC's list that a step can be, by cell and time
                was, now = ([x for x in said if x[1] == s["cell"] and abs(x[2] - s["at"]) < 0.06] for s in (one, two))
                kind = kinds[two["cell"]]
                most = max(t for x in was for y in now for q, way in kind.pins.items() if way == "output" for i in kind.pins if kind.pins[i] == "input" for t in table.delays(y[1], q, i, x[3], y[4]))
                self.assertLessEqual(two["adds"], 1.03 * most + 3, (one, two))
                steps += 1
        self.assertGreater(steps, 15)


@unittest.skipUnless(YOSYS and A7 and ICARUS and VERILATOR, "Needs Yosys, asap7, Icarus and Verilator.")
class SideBySide(Case):
    """The source in Verilator and the gates in Icarus, on the same made-up inputs for thousands of cycles. The cells' models are the process's own Verilog, which the stage never reads."""

    def printed(self, *command):
        got = subprocess.run([str(c) for c in command], capture_output=True, text=True, timeout=300, cwd=self.tmp)
        self.assertEqual(got.returncode, 0, got.stdout[-1000:] + got.stderr[-2000:])
        return [x for x in got.stdout.splitlines() if re.match(r"\d+ ", x)]

    def source(self, files, bench, *more):
        (self.tmp / "tb.v").write_text(bench)
        self.printed(VERILATOR, "--binary", "--timing", "-Wno-fatal", "-Wno-lint", "--top-module", "tb", "--Mdir", self.tmp / "obj", "-o", "source", *more, *files, "tb.v")
        return self.printed(self.tmp / "obj/source")

    def made(self, text):
        (self.tmp / "gates.v").write_text(text)
        models = [f for f in sorted((A7 / "verilog/stdcell").glob("asap7sc7p5t_*.v"))]
        self.printed(ICARUS, "-g2012", "-o", self.tmp / "gates.vvp", "-s", "tb", "tb.v", "gates.v", *models)
        return self.printed("vvp", "-n", self.tmp / "gates.vvp")

    def both(self, d, files, bench, *more, **options):
        self.gates(d, {"process": "asap7", **options})
        want = self.source(files, bench, *more)
        self.assertGreater(len(want), 1900)
        text = (self.out / "gates.v").read_text()
        self.assertEqual(self.made(text), want)
        return text, want

    def test_fifo_and_a_wrong_gate(self):
        at = ROOT / "chip/designs/fifo"
        text, want = self.both(folder.Folder(at), [at / "fifo.sv"], designs.FIFO_BENCH)
        wrong = re.sub(r"\bNAND2(xp?\d+\w*)", r"NOR2\1", text, count=1)
        self.assertNotEqual(wrong, text)
        self.assertNotEqual(self.made(wrong), want)

    def test_what_verilator_read(self):
        d = self.design(designs.MIXED, top="mixed")
        self.both(d, [d.path / "a.sv"], designs.MIXED_BENCH)
        self.assertTrue((self.out / "plain.v").exists())

    def test_the_accelerators_grid(self):
        at = ROOT / "perf/backends/rtl/designs/abacus"
        d = self.tmp / "abacus"
        shutil.copytree(at, d)
        made = json.loads((d / "chip.json").read_text())
        (d / "chip.json").write_text(json.dumps({**made, "parameters": {"GRID": 2}, "stages": {"gates": {"top": "grid"}}}))
        self.gates(folder.Folder(d), {"process": "asap7"})
        (self.tmp / "flat.sv").write_text(designs.GRID_FLAT)
        want = self.source([d / "types.sv", d / "grid.sv", "flat.sv"], designs.GRID_BENCH.replace("grid dut", "flat dut"))
        (self.tmp / "tb.v").write_text(designs.GRID_BENCH)
        self.assertGreater(len(set(x.split(" ", 1)[1] for x in want)), 100)
        self.assertEqual(self.made((self.out / "gates.v").read_text()), want)


@unittest.skipUnless(YOSYS and HD and VERILATOR, "Needs Yosys, sky130hd and Verilator.")
class Reader(Case):
    def same(self, source, top, change=lambda text: text):
        """Whether Yosys proves that the plain Verilog made from Verilator's tree equals Yosys's own reading of the source: (bits compared, bits proven)."""
        self.gates(folder.Folder(source), {"reader": "verilator", "top": top})
        (self.tmp / "plain.v").write_text(change((self.out / "plain.v").read_text()))
        files = " ".join(str(source / f) for f in folder.Folder(source).files)
        read = "; ".join(f"read_verilog -sv {f}; hierarchy -top {top}; proc; flatten; memory; opt_clean; rename {top} {name}; design -stash {name}" for f, name in ((files, "gold"), (self.tmp / "plain.v", "gate")))
        got = subprocess.run([YOSYS, "-Q", "-T", "-p", f"{read}; design -copy-from gold gold; design -copy-from gate gate; equiv_make gold gate both; hierarchy -top both; equiv_simple; equiv_induct; equiv_status"],
                             capture_output=True, text=True, timeout=300)
        m = re.search(r"Found (\d+) \$equiv cells in both:\s*Of those cells (\d+) are proven", got.stdout)
        self.assertTrue(m, got.stdout[-1000:] + got.stderr)
        return int(m[1]), int(m[2])

    def test_it_reads_as_yosys_does(self):
        n, proven = self.same(ROOT / "chip/designs/fifo", "fifo")
        self.assertEqual(n, proven)
        self.assertGreater(n, 20)
        adder = self.design(designs.ADDER).path
        n, proven = self.same(adder, "adder")
        self.assertEqual((n, proven), (5, 5))

    def test_a_wrong_reading_is_caught(self):
        n, proven = self.same(self.design(designs.ADDER).path, "adder", lambda text: re.sub(r" \+ ", " - ", text, count=1))
        self.assertLess(proven, n)


@unittest.skipUnless(YOSYS and HD, "Needs Yosys and sky130hd.")
class Findings(Case):
    def test_a_latch(self):
        got = self.gates(designs.LATCH)
        m, = self.said(got, "LATCH")
        self.assertEqual((m["line"], m["level"]), (4, "warning"))
        self.assertIn("q becomes 4 latches", m["text"])

    def test_two_drivers_fail(self):
        got = self.gates(designs.FOUGHT)
        self.assertEqual(got["status"], "fail")
        m, = self.said(got, "MULTIDRIVEN")
        self.assertIn(m["line"], (2, 3))
        self.assertIn("y is driven from more than one place", m["text"])

    def test_a_circle_fails_and_has_no_time(self):
        got = self.gates(designs.CIRCLE)
        self.assertEqual(got["status"], "fail")
        self.assertIn(self.said(got, "LOOP")[0]["line"], (3, 4))
        self.assertNotIn("Slowest path, without wires", [n["name"] for n in got["numbers"]])

    def test_what_is_not_needed(self):
        got = self.gates(designs.UNUSED)
        gone = {m["text"] for m in self.said(got, "GONE")}
        self.assertIn("No register is needed for idle: nothing uses it.", gone)
        self.assertTrue(any("still" in x for x in gone), gone)
        self.assertTrue(any("3 of the 4 bits of kept" in x for x in gone), gone)
        self.assertEqual([m["line"] for m in self.said(got, "INIT")], [3])
        self.assertTrue(any("loose" in m["text"] and m["line"] == 4 for m in self.said(got, "UNDRIVEN")), got["messages"])
        self.assertEqual(self.number(got, "Bits kept in registers"), 2)

    def test_a_mistake_in_the_source(self):
        got = self.gates("module bad(input logic a, output logic y);\n  assign y = a &;\nendmodule\n", top="bad")
        self.assertEqual(got["status"], "fail")
        self.assertEqual([(m["file"], m["line"]) for m in got["messages"] if m["level"] == "error"][:1], [("a.sv", 2)])

    def test_a_clock_too_fast(self):
        self.assertTrue(self.said(self.gates(designs.ADDER, period_ns=0.1), "SLOW"))
        self.assertFalse(self.said(self.gates(designs.ADDER, period_ns=100), "SLOW"))


@unittest.skipUnless(YOSYS and HD, "Needs Yosys and sky130hd.")
class Memories(Case):
    def test_a_large_one_stays_whole(self):
        got = self.gates(designs.MEMORY)
        self.assertEqual(got["status"], "pass")
        self.assertEqual(self.number(got, "Bits in memories left whole"), 32768)
        self.assertLess(self.number(got, "Area of the cells"), 5000)
        self.assertIn("without 32,768 bits of memory", got["answer"])
        m, = self.said(got, "MEMORY")
        self.assertEqual((m["level"], m["line"]), ("warning", 2))
        self.assertIn("1 of its 2 reads must give the word in the same cycle", m["more"])

    def test_a_given_area_is_kept_apart(self):
        got = self.gates(designs.MEMORY, stages={"gates": {"macros": {"words": {"area_um2": 41000, "from": "the maker's sheet"}}}})
        n = next(n for n in got["numbers"] if "chip.json" in n["name"])
        self.assertEqual((n["value"], n["basis"]), (41000, "the maker's sheet"))
        self.assertLess(self.number(got, "Area of the cells"), 5000)
        with self.assertRaises(Refused):
            self.gates(designs.MEMORY, stages={"gates": {"macros": {"words": {"area_um2": "big"}}}})

    def test_a_small_one_is_built(self):
        got = self.gates(designs.MEMORY, {"aim": "area"}, parameters={"WORDS": 4})
        self.assertEqual(self.number(got, "Bits kept in registers"), 4 * 32 + 32)
        self.assertGreater(self.number(got, "… memories built from registers"), 128 * 20)

    def test_too_large_to_build(self):
        with self.assertRaisesRegex(Refused, "words"):
            self.gates(designs.MEMORY, {"memories": "registers"}, parameters={"WORDS": 65536})


@unittest.skipUnless(YOSYS and HD, "Needs Yosys and sky130hd.")
class Compared(Case):
    def test_a_parameter(self):
        got = self.gates(designs.REGISTER, {"against": "W=8", "aim": "area"})
        rows = {r[0]: r for r in self.table(got, "Before (W=8)")["rows"]}
        self.assertEqual(rows["Cells"][1:4], ["8", "16", "+8"])
        self.assertEqual(rows["Bits kept in registers"][3], "+8")
        self.assertFalse((self.out / "against").exists())
        with self.assertRaises(Refused):
            self.gates(designs.REGISTER, {"against": "NOT=8"})

    def test_an_edit_and_a_moved_line(self):
        self.gates(designs.BLOCKS, {"aim": "area"}, top="two")
        same = self.gates("// one more line\n" + designs.BLOCKS, {"aim": "area"}, top="two")
        self.assertIn("Nothing changed", same["answer"])
        self.assertFalse([t for t in same["tables"] if t["title"] == "What changed, by line"])
        got = self.gates("// one more line\n" + designs.BLOCKS.replace("d + 1", "d ^ 1"), {"aim": "area"}, top="two")
        rows = self.table(got, "What changed, by line")["rows"]
        self.assertEqual(rows[0][0]["line"], 4)

    def test_another_folder(self):
        other = self.design(designs.REGISTER.replace("W = 16", "W = 4"), "other")
        got = self.gates(designs.REGISTER, {"against": str(other.path), "aim": "area"})
        self.assertEqual(self.table(got, "Before")["rows"][0][1:4], ["4", "16", "+12"])


@unittest.skipUnless(YOSYS and HD and A7, "Needs Yosys and both processes.")
class Processes(Case):
    def test_asap7_uses_no_made_up_cells(self):
        lib = cells.Library("asap7")
        self.assertFalse([f for f in lib.files if "FAKE" in str(f).upper()])
        got = self.gates(designs.REGISTER, {"process": "asap7"})
        self.assertEqual(self.number(got, "Bits kept in registers"), 16)
        self.assertTrue(any("teaching" in c for c in got["caveats"]))

    def test_registers_keep_their_names_and_lines(self):
        """asap7's registers only give the opposite of their bit. Each must still be known by its name and line, as on sky130hd."""
        for process in ("sky130hd", "asap7"):
            got = self.gates(designs.MULTIPLY, {"process": process})
            rows = {r[0]["line"]: r[3] for r in self.table(got, "By line")["rows"] if isinstance(r[0], dict)}
            self.assertEqual([rows[n] for n in (4, 5, 6)], [4, 4, 8], process)
            block = json.loads((self.out / "block0.json").read_text())
            names = {x[4] for x in block["gates"] if block["types"][x[0]][2] == "state"}
            self.assertEqual(names, {*(f"{n}[{k}]" for n in "xy" for k in range(4)), *(f"slow[{k}]" for k in range(8))})
            self.assertFalse(self.said(got, "GONE"))
            self.assertRegex(got["data"]["paths"][0]["to"], r"^(output )?slow\[")
            self.assertLess(got["data"]["untold"] / got["data"]["area"], 0.1)

    def test_asap7_is_proven_too(self):
        for text in (designs.MULTIPLY, designs.POINTED):
            got = self.gates(text, {"process": "asap7", "prove": True})
            self.assertEqual({b["status"] for b in got["data"]["proof"]}, {"proven"}, got["data"]["proof"])
        got = Proof.wrong(self, designs.POINTED, r"\b(NAND|NOR)2x(p?\d+)_", lambda m: {"NAND": "NOR", "NOR": "NAND"}[m[1]] + f"2x{m[2]}_", process="asap7")
        self.assertNotEqual({b["status"] for b in got["data"]["proof"]}, {"proven"})

    def test_nothing_of_the_library_is_left_behind(self):
        self.gates(designs.REGISTER, {"process": "asap7"})
        self.assertFalse([f.name for f in self.out.iterdir() if ".lib" in f.name or f.is_symlink()])


@unittest.skipUnless(YOSYS and HD, "Needs Yosys and sky130hd.")
class Kept(Case):
    def test_what_a_power_estimate_needs(self):
        """Every net of a register has its name in the source, under the number it has in gates.json; every kind of cell its leakage, as in the library's text."""
        self.gates(designs.REGISTER, {"aim": "area"})
        block = json.loads((self.out / "block0.json").read_text())
        ports = json.loads((self.out / "gates.json").read_text())["modules"]["register"]["ports"]
        self.assertEqual([block["nets"][str(b)] for b in ports["q"]["bits"]], [f"q[{k}]" for k in range(16)])
        cell = json.loads((self.out / "cells.json").read_text())["cells"]["sky130_fd_sc_hd__dfxtp_1"]
        text = next((HD / "lib").glob("*tt_025C_1v80.lib")).read_text()
        text = text[text.index('cell ("sky130_fd_sc_hd__dfxtp_1")'):]
        self.assertAlmostEqual(cell["leakage_nW"], float(re.search(r"cell_leakage_power : ([\d.]+)", text)[1]))
        self.assertEqual(set(cell["pins_fF"]) - {"Q"}, {"CLK", "D"})


class Without(Case):
    def test_missing_cells_are_named(self):
        with mock.patch.dict(os.environ, {"CHIP_PROCESSES": str(self.tmp / "none"), "HOME": str(self.tmp)}):
            missing = [t for t in GATES.module.tools() if not t.path]
        self.assertIn("cell files", [t.name for t in missing])

    def test_a_block_that_is_not_there(self):
        if not (YOSYS and HD):
            self.skipTest("Needs Yosys and sky130hd.")
        with self.assertRaisesRegex(Refused, "There are: register"):
            self.gates(designs.REGISTER, {"top": "nothing"})


if __name__ == "__main__":
    unittest.main()
