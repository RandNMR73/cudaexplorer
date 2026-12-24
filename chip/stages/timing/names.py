"""From a cell in the netlist back to the design: its block, its line, the register it is. Read from what the Gates stage leaves behind (gates.json, blocks.json, blockN.json) and,
after a layout, from its list of what it added and changed. The names are the ones OpenSTA uses: u1/_12_ for the cell _12_ in the block u1."""
from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from chipsuite import Refused

MOST_CELLS = 400_000
NO_LINE = "No single line"


@dataclass
class Cell:
    name: str                                                           # u1/_12_
    type: str
    kind: str                                                           # logic, register, memory (built from registers), macro, clock, added
    label: str = ""                                                     # for a register: u1.count[3], as the source spells it
    at: Optional[tuple] = None                                          # (file, line) when the cell came from one line alone
    lines: tuple = ()                                                   # when it came from several: up to four of them, as text
    block: str = ""                                                     # u1.sub, and "" for the top
    module: str = ""                                                    # that block's module, as written
    why: str = ""                                                       # for a cell the layout added
    flipped: bool = False                                               # a register whose label is that of the wire after an inverter


def plain(name) -> str:
    """A name without the backslashes that Tcl and Verilog put in it."""
    return name.replace("\\", "")


def gives(c, net) -> bool:
    return any(net in bits for p, bits in c["connections"].items() if c.get("port_directions", {}).get(p, "output") == "output")


class Names:
    """Every cell of the design by its name in the netlist."""

    def __init__(self, folder, result, layout=None):
        folder = Path(folder)
        self.top, self.process = result["data"]["top"], result["data"]["process"]
        self.modules = json.loads((folder / "gates.json").read_text())["modules"]
        self.blocks = {b["module"]: b for b in json.loads((folder / "blocks.json").read_text())}
        self.states, self.memories = {}, set()
        self.cells, self.macros = {}, []
        self.titles = {"": self.blocks[self.top]["title"]}
        self.details = {}
        for m, b in self.blocks.items():
            if not b["gates"]:
                raise Refused(f"The block {b['title']} has more cells than the Gates stage lists one by one, so nothing here could name a line. Take a smaller block: run Gates with top=NAME.")
            self.details[m] = json.loads((folder / b["gates"]).read_text())
        self.wires, self.inverters, self.settings = {}, {}, {}      # settings: a whole memory's parameters
        self.spelled = self.paired((folder / "gates.v").read_text())
        self.walk(self.top, "", "")
        self.added = {}
        if layout:
            self.laid(layout)

    def paired(self, text) -> dict:
        """{module: {cell in gates.json: its name in gates.v}}. Yosys gives cells without a name of their own a new one, _12_, only in the Verilog, which is what OpenROAD reads. Both files
        list the cells in one order; that each pair really is one cell is checked by its kind, and by every wire at every pin."""
        from .netlist import from_verilog
        out = {}
        for m in self.blocks:
            mod, flat = self.modules[m], from_verilog(text, m)
            here = [(n, c) for n, c in mod["cells"].items() if c["type"] != "$scopeinfo"]
            there, forth, back = list(flat.cells.items()), {}, {}
            same = len(here) == len(there)
            for (_, c), (_, (kind, pins)) in zip(here, there):
                same = same and plain(c["type"]) == plain(kind)
                for p, bits in c["connections"].items():
                    for a, b in zip(bits, pins.get(p, bits)):
                        same = same and forth.setdefault(a, b) == b and (not isinstance(a, int) or back.setdefault(b, a) == a)
            if not same:
                raise Refused("The two files of the gates, gates.v and gates.json, don't have the same cells in the same order, so no cell could be followed back to its line. Run Gates again.")
            out[m] = {n: x for (n, _), (x, _) in zip(here, there)}
        return out

    def walk(self, module, path, block):
        b, d = self.blocks[module], self.details[module]
        rows = iter(d["gates"])
        for name, c in self.modules[module]["cells"].items():
            if c["type"] == "$scopeinfo":
                continue
            row = next(rows)
            kind_, group = d["types"][row[0]][2], b["groups"][row[1]]
            full = plain(path + self.spelled[module][name])
            if kind_ == "block":
                inner = f"{block}.{name}" if block else name                # a block has a name of its own, the same in both files
                self.titles[plain(inner)] = self.blocks[c["type"]]["title"]
                self.walk(c["type"], full + "/", plain(inner))
                continue
            label = (f"{block}." if block else "") + row[4] if len(row) > 4 else ""
            kind = "macro" if kind_ == "macro" else "memory" if group["kind"] == "memory" else "register" if kind_ == "state" else "logic"
            flipped = False
            if kind_ == "state" and row[4:] and row[4].startswith("$"):
                was = self.beyond(module, c)
                if was:
                    name_, group_ = was
                    label, flipped = (f"{block}." if block else "") + name_, True
                    if not group["at"] and group_["kind"] == "line":
                        group = {**group, "at": group_["at"]}
            lone = group["kind"] in ("line", "register", "memory")
            cell = Cell(full, c["type"], kind, label, tuple(group["at"]) if lone and group["at"] else None,
                        tuple(x for x in group["name"].split(", ") if x) if group["kind"] == "shared" else (), block, self.titles[block], flipped=flipped)
            self.cells[full] = cell
            for pin, bits in c["connections"].items():                  # what the source calls the wire at each pin, where it has a name for it
                for k, net in enumerate(bits):
                    if str(net) in d["nets"]:
                        self.wires[f"{full}/{pin}" if len(bits) == 1 else f"{full}/{pin}[{k}]"] = (f"{block}." if block else "") + d["nets"][str(net)]
            if kind == "macro":
                self.macros.append(cell)
                self.settings[full] = c.get("parameters", {})
            if kind_ == "state":
                self.states[full] = cell
            if len(self.cells) > MOST_CELLS:
                raise Refused(f"The design has over {MOST_CELLS:,} cells with all copies of its blocks. Take a smaller block: run Gates with top=NAME.")

    def clocked_reads(self, name) -> bool:
        """Whether a memory left whole gives out a word only after the clock's next edge."""
        return "1" in str(self.settings.get(name, {}).get("RD_CLK_ENABLE", "1"))

    def beyond(self, module, c):
        """asap7's registers give out the opposite of their value, on a wire no source names. The name is after the inverter: (the name, the inverter's place), or None."""
        if module not in self.inverters:
            d, b = self.details[module], self.blocks[module]
            self.inverters[module] = found = {}
            for row in d["gates"]:
                if len(row[2]) == 1 and len(row[3]) == 1 and re.search(r"(^|_)inv", d["types"][row[0]][0], re.I) and str(row[3][0]) in d["nets"]:
                    found.setdefault(row[2][0], (d["nets"][str(row[3][0])], b["groups"][row[1]]))
        return next((self.inverters[module][b] for bits in c["connections"].values() for b in bits if b in self.inverters[module] and gives(c, b)), None)

    def laid(self, changes):
        """What the layout did to the cells: `changes` is its added.json."""
        for name, (was, now, _) in changes["changed"].items():
            if plain(name) in self.cells:
                self.cells[plain(name)].type = now
        for name in changes["removed"]:
            self.cells.pop(plain(name), None)
            self.states.pop(plain(name), None)
        for name, (kind, _, why) in changes["added"].items():
            name = plain(name)
            block = name.rpartition("/")[0].replace("/", ".")
            self.added[name] = self.cells[name] = Cell(name, kind, "clock" if "clock" in why else "added", "", None, (), block if block in self.titles else "", self.titles.get(block, self.titles[""]), why)

    def of_pin(self, pin) -> tuple:
        """(the cell, or None for a port of the design; the pin's name) from u1/_12_/D."""
        name, _, last = plain(pin).rpartition("/")
        return self.cells.get(name), last

    def end(self, pin) -> dict:
        """The start or end of a path in the source's words: {"text", "at", "port"}."""
        cell, last = self.of_pin(pin)
        if cell is None:
            port = plain(pin)
            whole = re.sub(r"\[\d+\]$", "", port)
            return {"text": port, "at": None, "port": True, "group": f"port {whole}", "block": ""}
        text = cell.label or cell.name
        return {"text": text, "at": list(cell.at) if cell.at else None, "port": False, "group": f"{cell.at[0]}:{cell.at[1]}" if cell.at else f"{text.split('[')[0]}", "block": cell.block, "cell": cell.name}
