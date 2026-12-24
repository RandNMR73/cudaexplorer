"""The chip processes this stage knows, and what their cells are: name, area, what each output computes. Read from the process's own Liberty files; nothing here is
typed over from a datasheet. A process is found by its files, and never downloaded."""
from __future__ import annotations

import fnmatch
import functools
import gzip
import os
import re
from dataclasses import dataclass, field
from pathlib import Path

from chipsuite import Refused
from chipsuite.folder import home

ORFS = "src/orfs/flow/platforms"


@dataclass(frozen=True)
class Process:
    """`flops` is the file with the registers: Yosys looks for them in one file only. `dont` are cells that OpenROAD's own scripts leave out too."""
    name: str
    about: str
    corner: str
    libs: tuple
    flops: str
    dont: tuple
    ties: tuple                                                         # the cells that give a constant 1 and 0, with their pins
    driver: str                                                         # what is assumed to drive each register's output and each input, for ABC
    load_ff: float                                                      # and the load on each end of a path
    latches: str
    real: bool
    macros: str = ""


SKY = "sky130_fd_sc_hd__"
A7 = "_ASAP7_75t_R"
PROCESSES = {p.name: p for p in (
    Process("sky130hd", "SkyWater 130 nm, high density cells", "typical, 25 °C, 1.80 V", ("lib/sky130_fd_sc_hd__tt_025C_1v80.lib",), "lib/sky130_fd_sc_hd__tt_025C_1v80.lib",
            (SKY + "probe*", SKY + "lpflow_*"), ((SKY + "conb_1", "HI"), (SKY + "conb_1", "LO")), SKY + "buf_1", 5, "cells_latch_hd.v", True),
    # The _FAKE files beside these hold registers that were never drawn, so they aren't in the list. R is the regular one of its three kinds of transistor
    Process("asap7", "ASAP7, 7 nm: a process for teaching, which nobody makes", "typical, 25 °C, 0.70 V", tuple(f"lib/NLDM/asap7sc7p5t_{k}_RVT_TT_nldm_{d}.lib{z}" for k, d, z in (
        ("SIMPLE", "211120", ".gz"), ("INVBUF", "220122", ".gz"), ("AO", "211120", ".gz"), ("OA", "211120", ".gz"), ("SEQ", "220123", ""))), "lib/NLDM/asap7sc7p5t_SEQ_RVT_TT_nldm_220123.lib",
            ("*x1p*", "*xp*", "SDF*", "ICG*"), (("TIEHIx1" + A7, "H"), ("TIELOx1" + A7, "L")), "BUFx2" + A7, 3.898, "yoSys/cells_latch_R.v", False, "fakeram"),
)}


def places():
    given = os.environ.get("CHIP_PROCESSES")
    return [Path(given).expanduser()] if given else [home() / "processes", Path.home() / ".local/share/chip-tools" / ORFS]


def folder(name) -> Path | None:
    """Where a process's files are, if every one that is needed is there."""
    p = PROCESSES[name]
    return next((at / name for at in places() if all((at / name / f).is_file() for f in (*p.libs, p.latches))), None)


@dataclass
class Cell:
    name: str
    area: float = 0.0
    kind: str = "logic"                                                 # logic, register, latch, or other for one whose outputs aren't given
    pins: dict = field(default_factory=dict)                            # pin: input or output
    does: dict = field(default_factory=dict)                            # output: what it computes, as the library says it
    leak_nw: float = None                                               # what it uses when nothing changes, if the library says
    loads: dict = field(default_factory=dict)                           # pin: its capacitance in fF


LOAD = re.compile(r"capacitive_load_unit\s*\(\s*([\d.]+)\s*,\s*\"?(ff|pf)\"?\s*\)", re.I)
GROUP = re.compile(r'\s*(\w+)\s*\(\s*"?([^")]*)"?[^)]*\)\s*\{')
VALUE = re.compile(r'\s*(area|direction|function|three_state|cell_leakage_power|capacitance|leakage_power_unit)\s*:\s*"?([^";]+?)"?\s*(?:;|$)')


@functools.lru_cache(maxsize=16)
def read(path, stamp) -> dict:
    """{name: Cell} of a Liberty file. Its delays are left to ABC. `stamp` is the file's time, so that a changed file is read again."""
    out, stack, cell, pin, nw, ff = {}, [], None, None, None, None
    with (gzip.open(path, "rt") if str(path).endswith(".gz") else open(path)) as f:
        for line in f:
            if "{" not in line and "}" not in line and ":" not in line:
                m = LOAD.search(line)
                if m:
                    ff = float(m[1]) * {"ff": 1, "pf": 1000}[m[2].lower()]
                continue
            m = GROUP.match(line)
            if m:
                stack.append(m[1])
                if m[1] == "cell":
                    cell = out[m[2]] = Cell(m[2])
                elif m[1] == "pin" and len(stack) == 3:
                    pin = m[2]
                elif m[1] in ("ff", "latch", "ff_bank", "latch_bank", "statetable") and len(stack) == 3:
                    cell.kind = {"f": "register", "l": "latch"}.get(m[1][0], "other")
                if "}" in line[m.end():]:
                    stack.pop()
                continue
            if "{" in line:
                stack.append("?")
            m = VALUE.match(line) if len(stack) in (1, 2, 3) else None
            if m and len(stack) == 1:
                unit = re.fullmatch(r"([\d.]+)\s*([munp])W", m[2]) if m[1] == "leakage_power_unit" else None
                nw = float(unit[1]) * {"m": 1e6, "u": 1e3, "n": 1, "p": 1e-3}[unit[2]] if unit else nw
                m = None
            if m and stack[-1] == "cell" and m[1] == "area":
                cell.area = float(m[2])
            elif m and stack[-1] == "cell" and m[1] == "cell_leakage_power" and nw:
                cell.leak_nw = float(m[2]) * nw
            elif m and stack[-1] == "pin":
                if m[1] == "direction":
                    cell.pins[pin] = m[2].strip()
                elif m[1] == "function":
                    cell.does[pin] = m[2].strip()
                elif m[1] == "three_state":
                    cell.kind = "other"
                elif m[1] == "capacitance" and ff:
                    cell.loads[pin] = float(m[2]) * ff
            if "}" in line and stack:
                stack.pop()
    if any(c.pins and "output" in c.pins.values() and not c.area for c in out.values()):
        raise Refused(f"{path} has cells without an area, so nothing can be added up from it.")
    for c in out.values():
        if c.kind == "logic" and any(d == "output" and p not in c.does for p, d in c.pins.items()):
            c.kind = "other"
    return out


class Library:
    """A process's cells, and the files with them for Yosys and ABC."""

    def __init__(self, name):
        if name not in PROCESSES:
            raise Refused(f"There is no process {name} here. There are: {', '.join(PROCESSES)}.")
        self.process, self.at = PROCESSES[name], folder(name)
        if not self.at:
            raise Refused(f"The cell files of {name} aren't on this computer. They were looked for in {' and '.join(str(p / name) for p in places())}.")
        self.files = [self.at / f for f in self.process.libs]
        self.cells = {}
        for f in self.files:
            self.cells.update(read(str(f), f.stat().st_mtime_ns))
        if not self.cells or not any(c.kind == "register" for c in self.cells.values()):
            raise Refused(f"The cell files of {name} in {self.at} have no registers in them, so something is wrong with them.")

    def unzipped(self, to) -> list[Path]:
        """The Liberty files as plain text: ABC doesn't read the packed ones."""
        out = []
        for f in self.files:
            if f.suffix == ".gz":
                plain = to / f.stem
                if not plain.exists():
                    plain.write_bytes(gzip.decompress(f.read_bytes()))
                f = plain
            out.append(f)
        return out

    def allowed(self, name) -> bool:
        return not any(fnmatch.fnmatchcase(name, p) for p in self.process.dont)

    def smallest_register(self) -> Cell:
        """The smallest cell that keeps one bit, out of those Yosys may use."""
        return min((c for c in self.cells.values() if c.kind == "register" and self.allowed(c.name)), key=lambda c: (c.area, c.name))

    def basis(self, tool) -> str:
        p = self.process
        return f"{p.name} ({p.about}), {tool}, {p.corner}"


# --- what a cell computes, on many inputs at once: each signal is a whole number with one bit for each of them

@functools.lru_cache(maxsize=None)
def compiled(text):
    """A Liberty function as Python: (A&B) | (!C), A*B + C', and so on. Takes a dict of pin: number, and the number with every bit set."""
    parts, at = re.findall(r"[A-Za-z_]\w*|[01]|[()!*&+|^']", text.replace('"', "")), 0
    if "".join(parts) != re.sub(r'[\s"]', "", text):
        raise ValueError(f"the function {text}")

    def peek():
        return parts[at] if at < len(parts) else ""

    def take():
        nonlocal at
        at += 1
        return parts[at - 1]

    def one():
        t = take()
        if t == "!":
            return f"(m ^ {one()})"
        got = "m" if t == "1" else "0" if t == "0" else f"v[{t!r}]"
        if t == "(":
            got = level(0)
            take()
        while peek() == "'":
            take()
            got = f"(m ^ {got})"
        return got

    def level(i):
        if i == 3:
            return one()
        ops, sign = (("+", "|"), ("^",), ("*", "&"))[i], "|^&"[i]
        got = level(i + 1)
        while peek() in ops and peek() or i == 2 and (peek() in ("!", "(") or re.match(r"\w", peek())):
            if peek() in ops:
                take()
            got = f"({got} {sign} {level(i + 1)})"
        return got
    return eval(f"lambda v, m: {level(0)}", {})                         # noqa: S307  made above of nothing but names, 0, 1 and operators
