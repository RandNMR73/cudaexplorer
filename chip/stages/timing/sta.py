"""How Timing and Power ask OpenSTA, which is part of OpenROAD: which netlist, which constraints, and how much of the wires is known. Either

  guessed   the netlist from Gates. There is no layout, so each wire's length is what the process's library says for its number of loads, with the resistance and capacitance of one of its metals
  none      the same without any wire, for a process whose library has no such table
  routed    the netlist and the wires that the Layout stage left behind, with the resistance and capacitance extracted from them"""
from __future__ import annotations

import importlib
import json
import re

from chipsuite import Refused, asks, stages

from .names import Names

METAL = {"sky130hd": "met2"}                                            # whose resistance and capacitance a guessed wire gets: where OpenROAD's scripts for the process put most short wires
WIRES = {"label": "Wires", "default": "auto", "values": ["auto", "guessed", "routed"],
         "about": "auto: the wires of the Layout stage if it has run on these gates, a guess otherwise. guessed: before any layout. routed: with the layout, which is made now if there is none"}
PERIOD = {"label": "Clock period, ns", "default": 0.0, "about": "how long a clock cycle lasts. 0: as in the layout, or as chip.json says"}


def part(stage, name):
    """A file of another stage. Loading the stage first makes its folder a package."""
    s = stages.find(stage)
    if s.fault:
        raise Refused(s.fault)
    return importlib.import_module(f"chip_stage_{stage}.{name}")


class Setup:
    """Everything OpenSTA is given for one design."""

    def __init__(self, job):
        self.job, d = job, job.design
        self.gates, self.folder = job.earlier("gates")
        self.layout = self.record = None
        if self.gates["data"].get("untold") is None or not (self.folder / "gates.v").is_file():
            raise Refused("Run Gates again: its last result is from before this stage could read it.", asks(stage="gates"))
        want = job.options["wires"]
        if want == "routed" or want == "auto" and self.is_laid_out(d):
            self.record, self.layout = stages.find("layout").module.routed(job)
        self.top = self.gates["data"]["top"]
        self.process = part("layout", "process").Process(self.gates["data"]["process"])
        self.names = Names(self.folder, self.gates, json.loads((self.layout / "added.json").read_text()) if self.layout else None)
        ports = self.names.modules[self.top]["ports"]
        self.inputs = [n for n, p in ports.items() if p["direction"] == "input"]
        self.clock = d.clock if d.clock in ports else None
        self.no_clock = "" if self.clock else (f"{self.top} has no input {d.clock}, which chip.json calls the clock" if d.clock else "nothing says which input is the clock")
        self.asked = job.options["period_ns"] or (self.record["clock"]["period_ns"] if self.record and self.record["clock"] else None) or d.period_ns
        if self.asked and not 0.001 <= self.asked <= 1e6:
            raise Refused("The clock period should be from 0.001 ns to a millisecond.", asks("period_ns"))
        table = None if self.layout else self.lengths()
        self.wires = "routed" if self.layout else "guessed" if table else "none"
        self.table = table

    @staticmethod
    def is_laid_out(d) -> bool:
        got = stages.kept(d, "layout")
        if not got or got["stale"] or got["status"] == "fail" or "run" not in got.get("data", {}):
            return False
        return not part("layout", "run").gates_changed(d, got)

    @property
    def tool(self) -> str:
        return f"OpenSTA in OpenROAD {next(t.version for t in self.job.stage.tools() if t.name == 'openroad').strip()}"

    @property
    def basis(self) -> str:
        return f"{self.process.basis(self.tool)}; {self.wires_short}"

    @property
    def wires_short(self) -> str:
        return {"routed": "wires extracted from the routed layout", "guessed": "wires guessed, before any layout", "none": "without any wires"}[self.wires]

    @property
    def wires_said(self) -> str:
        """How far the wires can be trusted, in a sentence."""
        if self.wires == "routed":
            return "Wire delays are extracted from the routed layout: OpenROAD worked out each wire's resistance and capacitance."
        if self.wires == "guessed":
            return (f"Wire delays are guessed, because there is no layout yet (none is needed for this): each wire is as long as {self.process.kit.name}'s library says for its number of loads, {self.table[0][1]:.0f} µm for one, "
                    f"with the resistance and capacitance of {METAL[self.process.kit.name]}. Run Layout for real wires.")
        return f"Wires are left out: there is no layout yet, and {self.process.kit.name}'s library has no lengths to guess from. Real times are longer. Run Layout for real wires."

    # --- wires before a layout

    def lengths(self):
        """[(loads, µm)] from the library's wire load table, or None."""
        metal = METAL.get(self.process.kit.name)
        if not metal:
            return None
        text = self.process.library.files[0].read_text()
        default = re.search(r'default_wire_load\s*:\s*"?(\w+)"?', text)
        group = default and re.search(rf'wire_load\s*\(\s*"?{default[1]}"?\s*\)\s*\{{(.*?)\}}', text, re.S)
        rows = [(int(a), float(b)) for a, b in re.findall(r"fanout_length\s*\(\s*(\d+)\s*,\s*([\d.]+)\s*\)", group[1])] if group else []
        rc = re.search(rf"set_layer_rc\s+-layer\s+{metal}\s+-capacitance\s+(\S+)\s+-resistance\s+(\S+)", self.process.path(self.process.kit.rc).read_text())
        if not rows or not rc:
            return None
        rows = [r for i, r in enumerate(rows) if not i or r[1] > rows[i - 1][1]]                 # sky130's last row is shorter than the one before it: a slip in the file
        self.per_um, self.slope = (float(rc[1]), float(rc[2])), float(re.search(r"slope\s*:\s*([\d.]+)", group[1])[1])
        return rows

    def guess_library(self) -> str:
        points = " ".join(f"fanout_length({n}, {um});" for n, um in self.table)
        return ('library("kx_wires") { time_unit : "1ns"; voltage_unit : "1V"; current_unit : "1mA"; pulling_resistance_unit : "1kohm"; leakage_power_unit : "1nW"; capacitive_load_unit(1, "pf"); '
                f'delay_model : "table_lookup";\n  wire_load("guess") {{ capacitance : {self.per_um[0]}; resistance : {self.per_um[1]}; slope : {self.slope}; {points} }}\n}}\n')

    # --- the script's beginning

    def io_delay(self, which, period):
        """What is left to the world outside: (ns, whether the design says so)."""
        said = self.job.design.settings.get("stages", {}).get("timing", {}).get(which)         # Power goes by Timing's settings
        if said is None:
            return period * part("layout", "run").IO_SHARE, False
        if isinstance(said, bool) or not isinstance(said, (int, float)):
            raise Refused(f"chip.json's stages.timing.{which} should be a number of ns.")
        return float(said), True

    def constraints(self, period) -> str:
        q, kit = part("layout", "run").quoted, self.process.kit
        text = part("layout", "run").constraints(self.clock, period, kit)
        if not self.layout:                                             # one small buffer can't drive every register: until its tree is built, the clock's edge is a perfect one
            text = re.sub(r"(set_driving_cell .*)\[all_inputs\]", r"\1[all_inputs -no_clocks]", text)
        if self.clock:
            c = q(self.clock)
            into, out = self.io_delay("input_delay_ns", period)[0], self.io_delay("output_delay_ns", period)[0]
            text += f"set_input_delay {into:g} -clock {c} [all_inputs -no_clocks]\nset_output_delay {out:g} -clock {c} [all_outputs]\n"
            if self.layout:
                text += "set_propagated_clock [all_clocks]\n"
        return text

    def script(self, period) -> str:
        """Tcl that reads the design and its constraints, in ns, pF and W. The files it writes go to the folder it runs in."""
        q, p, kit = part("layout", "run").quoted, self.process, self.process.kit
        out = [f"source {q(p.path(kit.before))}"] if kit.before else []
        out += [f"read_lef {q(p.path(f))}" for f in (kit.tech, kit.cells)] + [f"read_liberty {q(f)}" for f in p.library.files]
        netlist = self.layout / "route.v" if self.layout else self.folder / "gates.v"
        whole = {m.type for m in self.names.macros}
        if whole:
            (self.job.out / "netlist.v").write_text(part("timing", "netlist").without(netlist.read_text(), whole))
            netlist = self.job.out / "netlist.v"
        out += [f"read_verilog {q(netlist)}", f"link_design {q(self.top)}",
                "set_cmd_units -time ns -capacitance pF -resistance kOhm -voltage V -current mA -power W -distance um"]
        (self.job.out / "constraints.sdc").write_text(self.constraints(period))
        out += ["source constraints.sdc"]
        if self.layout:
            out += [f"read_spef {q(self.layout / 'route.spef')}"]
        elif self.table:
            (self.job.out / "wires.lib").write_text(self.guess_library())
            out += ["read_liberty wires.lib", "set_wire_load_mode top", "set_wire_load_model -library kx_wires -name guess"]
        return "\n".join(out) + "\n"

    def run(self, name, period, then, seconds=1800) -> str:
        """Run OpenSTA on the design with the Tcl in `then`. Returns all it said; its own errors are Refused, with its words."""
        file = self.job.out / f"{name}.tcl"
        file.write_text(self.script(period) + then + '\nputs "@finished"\n')
        code, said = self.job.call([self.job.tool("openroad"), "-no_init", "-no_splash", "-exit", file.name], seconds, cwd=self.job.out)
        if code is None:
            raise Refused(f"OpenSTA took over {seconds // 60} minutes and was stopped. Take a smaller block.", asks("top", stage="gates"))
        if code or "@finished" not in said:
            wrong = re.findall(r"^(?:\[ERROR[^\n]*|Error:[^\n]*)", said, re.M)
            raise Refused(f"OpenSTA stopped: {(wrong[0] if wrong else said.strip()[-400:])}")
        for f in (file.name, "constraints.sdc", "wires.lib", "netlist.v"):
            (self.job.out / f).unlink(missing_ok=True)
        return said


CORNER = ("One corner only: {corner}. A real chip must also meet its clock with slow transistors, heat and low voltage, and hold its values with fast ones, cold and high voltage. "
          "Those corners' files aren't here, so this is not sign-off timing.")
