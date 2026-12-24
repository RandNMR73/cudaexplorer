"""Whose each cell is: the block it sits in, and the line of the source it comes from, as the Gates stage found it. The layout's names are the netlist's, with the blocks' names before
them, so a cell is followed from the wire on the screen to the Verilog."""
from __future__ import annotations

import json
import re
from dataclasses import dataclass

from .geometry import lines

NAME = r"(?:\\\S+ |[A-Za-z_$][\w$]*)"
CELL = re.compile(rf"^  ({NAME}) ({NAME}) \($")


@dataclass(frozen=True)
class Owner:
    block: str                                                          # "" for the top, else u1/u2
    file: str = None
    line: int = None
    says: str = ""                                                      # the register's name, or the lines when several share the cell
    shared: bool = False


def named(file) -> dict:
    """{module: [(cell type, name)]} of the netlist that Yosys wrote, in its order."""
    out, at = {}, None
    for line in lines(file):
        if line.startswith("module "):
            at = out.setdefault(re.match(rf"module ({NAME})", line)[1].strip().lstrip("\\"), [])
        elif line.startswith("endmodule"):
            at = None
        elif at is not None:
            m = CELL.match(line)
            if m:
                at.append((m[1].strip().lstrip("\\"), m[2].strip().lstrip("\\")))
    return out


def owners(gates, top) -> tuple[dict, list, list]:
    """({cell: Owner}, the blocks as {path, module, title}, what couldn't be followed). `gates` is the folder of the Gates stage's outputs.

    Yosys gives cells other names in Verilog than in its JSON, which has their lines. Both list a module's cells in one order. That is only relied on where every cell has the same
    type in both, one after the other."""
    names, made, lost = named(gates / "gates.v"), json.loads((gates / "gates.json").read_text())["modules"], []
    where, titles = {}, {}
    for b in json.loads((gates / "blocks.json").read_text()):
        mod = b["module"]
        titles[mod] = b["title"]
        if not b["gates"]:
            lost.append(f"{b['title']} is too large to give each of its cells a line")
            continue
        got = json.loads((gates / b["gates"]).read_text())
        types = [got["types"][r[0]][0] for r in got["gates"]]
        if types != [c["type"] for c in made[mod]["cells"].values()] or types != [t for t, _ in names.get(mod, [])]:
            lost.append(f"the cells of {b['title']} couldn't be matched to their lines")
            continue
        for (_, name), r in zip(names[mod], got["gates"]):
            g = b["groups"][r[1]]
            file, line = g["at"] or (None, None)
            where[mod, name] = (file, line, r[4] if len(r) > 4 and g["kind"] == "register" else g["name"] if g["kind"] in ("shared", "memory") else "", g["kind"] == "shared")
    found, blocks = {}, []

    def go(mod, path):
        blocks.append({"path": path, "module": mod, "title": titles.get(mod, mod)})
        for kind, name in names.get(mod, []):
            full = f"{path}/{name}" if path else name
            if kind in names:
                go(kind, full)
            else:
                found[full] = Owner(path, *where.get((mod, name), ()))
    go(top, "")
    return found, blocks, lost
