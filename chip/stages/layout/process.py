"""What a process needs beyond its cells for a layout: where its files are, the layers pins and wires may use, and the cells that fill gaps. The files themselves are read or run
from where OpenROAD-flow-scripts puts them, and nothing is copied from them."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from chipsuite import Refused
from chipsuite.stages import OWN, find


@dataclass(frozen=True)
class Kit:
    name: str
    about: str
    real: bool
    corner: str
    tech: str                                                           # LEF of the layers, then of the cells
    cells: str
    site: str
    layers: tuple                                                       # the metals, lowest first, as the LEF calls them
    pins: tuple                                                         # layers for pins at the left and right edges, and at the top and bottom
    signal: tuple                                                       # lowest and highest layer of signals, and of clocks
    clock: tuple
    tracks: str
    tap: str
    power: str
    connect: str
    rc: str
    rcx: tuple                                                          # wire extraction rules: the first that is there
    env: dict                                                           # what the process's own scripts expect to be told
    fill: tuple
    clock_buffers: tuple
    driver: tuple                                                       # what is assumed to drive each input: cell, pin
    load_pf: float                                                      # and what each output drives
    least_um: float                                                     # the smallest core whose power grid still has a strap of each net
    margin_um: float
    gds: str
    lyt: str
    drc: str
    lvs: str = ""
    cdl: str = ""
    before: str = ""                                                    # a script to run before the libraries are read


SKY, A7 = "sky130_fd_sc_hd__", "_ASAP7_75t_R"
KITS = {k.name: k for k in (
    Kit("sky130hd", "SkyWater 130 nm, high density cells", True, "typical, 25 °C, 1.80 V", "lef/sky130_fd_sc_hd.tlef", "lef/sky130_fd_sc_hd_merged.lef", "unithd",
        ("li1", "met1", "met2", "met3", "met4", "met5"), ("met3", "met2"), ("met1", "met5"), ("met3", "met5"), "make_tracks.tcl", "tapcell.tcl", "pdn.tcl", "global_connect.tcl", "setRC.tcl",
        ("rcx_patterns.rules", "src/OpenROAD/test/sky130hd/sky130hd.rcx_rules"), {"TAP_CELL_NAME": SKY + "tapvpwrvgnd_1"}, tuple(f"{SKY}fill_{n}" for n in (1, 2, 4, 8)),
        tuple(f"{SKY}clkbuf_{n}" for n in (4, 8)), (SKY + "buf_1", "X"), 0.01, 60, 5, "gds/sky130_fd_sc_hd.gds", "sky130hd.lyt", "drc/sky130hd_drc.py", "lvs/sky130hd_lvs.py", "cdl/sky130hd.cdl"),
    Kit("asap7", "ASAP7, 7 nm: a process for teaching, which nobody makes", False, "typical, 25 °C, 0.70 V", "lef/asap7_tech_1x_201209.lef", "lef/asap7sc7p5t_28_R_1x_220121a.lef", "asap7sc7p5t",
        tuple(f"M{n}" for n in range(1, 10)), ("M4", "M5"), ("M2", "M7"), ("M4", "M7"), "openRoad/make_tracks.tcl", "openRoad/tapcell.tcl", "openRoad/pdn/grid_strategy-M1-M2-M5-M6.tcl",
        "openRoad/pdn/global_connect.tcl", "setRC.tcl", ("rcx_patterns.rules",), {"TAP_CELL_NAME": "TAPCELL" + A7, "MACRO_ROWS_HALO_X": "2", "MACRO_ROWS_HALO_Y": "2"},
        tuple(f"{c}{A7}" for c in ("FILLERxp5", "FILLER", "DECAPx1", "DECAPx2", "DECAPx4", "DECAPx6", "DECAPx10")), tuple(f"BUFx{n}{A7}" for n in (4, 8)), ("BUFx2" + A7, "Y"), 0.003898, 12, 1,
        "gds/asap7sc7p5t_28_R_220121a.gds", "KLayout/asap7.lyt", "drc/asap7_drc.py", before="liberty_suppressions.tcl"),
)}


class Process:
    """A kit with its folder, and the Gates stage's own description of its cells."""

    def __init__(self, name):
        cells = gates("cells")
        if name not in KITS:
            raise Refused(f"There is no layout for {name} here. There is for: {', '.join(KITS)}.")
        self.kit, self.library = KITS[name], cells.Library(name)
        self.at = self.library.at
        lost = [f for f in (self.kit.tech, self.kit.cells, self.kit.tracks, self.kit.tap, self.kit.power, self.kit.connect, self.kit.rc) if not (self.at / f).is_file()]
        if lost:
            raise Refused(f"{name}'s folder is without {', '.join(lost)}, so nothing can be placed. The Gates stage says where the folder comes from.")

    def path(self, name) -> Path:
        return self.at / name

    def rules(self):
        """The file for wire extraction, and what to call it. sky130hd's own is a link into a kit that may not be here; OpenROAD's sources have one made for the same process."""
        for f in self.kit.rcx:
            for root, name in ((self.at, f"{self.kit.name}/{f}"), (OWN, f)):
                if (root / f).is_file():
                    return root / f, name
        raise Refused(f"The rules for extracting {self.kit.name}'s wires aren't on this computer: {' or '.join(self.kit.rcx)}.")

    def basis(self, tool) -> str:
        return f"{self.kit.name} ({self.kit.about}), {tool}, {self.kit.corner}"


def gates(name):
    """A file of the Gates stage, which knows the processes and where their files are."""
    import importlib
    stage = find("gates")
    if stage.fault:
        raise Refused(stage.fault)
    return importlib.import_module(f"chip_stage_gates.{name}")
