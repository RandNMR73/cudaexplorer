"""A design as Yosys reads it: one flat list of cells in JSON, with the few changes a proof needs. Nothing here knows Verilog or runs a solver."""
from __future__ import annotations

import copy
import json
import re

FF = re.compile(r"\$(_)?(s?dff|adff|aldff|dffsr|ff|dlatch|adlatch|dlatchsr|sr)")
HIDDEN = re.compile(r"[$]|(^|\.)kx(\d|_)")


def number(text) -> int:
    """A parameter of Yosys's JSON: a number, or its bits as text."""
    return text if isinstance(text, int) else int(re.sub("[^01]", "0", text) or "0", 2)


class Net:
    def __init__(self, doc, top=None):
        self.doc = doc
        self.top = top or next(n for n, m in doc["modules"].items() if number(m.get("attributes", {}).get("top", 0)))
        self.m = doc["modules"][self.top]
        # Yosys makes up names with a number for what has none, and counts from the start in each run: under another name they can't meet the ones that it makes up next
        for k in ("cells", "netnames"):
            self.m[k] = {("$kx" + n if n.startswith("$auto$") else n): x for n, x in self.m[k].items()}
        self.cells, self.names, self.ports = self.m["cells"], self.m["netnames"], self.m["ports"]
        self.last = max([1, *(b for w in self.names.values() for b in w["bits"] if isinstance(b, int)), *(b for c in self.cells.values() for w in c["connections"].values() for b in w if isinstance(b, int)),
                         *(b for p in self.ports.values() for b in p["bits"] if isinstance(b, int))])
        self.scopes = sorted((n for n, c in self.cells.items() if c["type"] == "$scopeinfo"), key=len, reverse=True)              # every block inside, the innermost first
        for n in [n for n, c in self.cells.items() if c["type"] in ("$print", "$scopeinfo")]:
            del self.cells[n]

    @classmethod
    def load(cls, file):
        with open(file) as f:
            return cls(json.load(f))

    def copy(self):
        return Net(copy.deepcopy({"creator": "", "modules": {self.top: self.m}}), self.top)

    def plus(self, items):
        """This design with some asserts, assumes and covers in it: (name, kind, a, en). The rest is shared, not copied."""
        out = copy.copy(self)
        out.m = {**self.m, "cells": dict(self.cells)}
        out.cells = out.m["cells"]
        for name, kind, a, en in items:
            out.check(name, kind, a, en)
        return out

    def save(self, file):
        """What Yosys would drop because no output uses it stays: a rule may be about it, and a run that is shown must not have a made-up value for it."""
        self.m.setdefault("attributes", {})["top"] = 1
        for n, w in self.names.items():
            if not HIDDEN.search(n):
                w.setdefault("attributes", {})["keep"] = 1
        with open(file, "w") as f:
            json.dump({"creator": "chip/stages/prove", "modules": {self.top: self.m}}, f)

    # --- adding to it

    def bits(self, n) -> list:
        self.last += n
        return list(range(self.last - n + 1, self.last + 1))

    def wire(self, name, bits, **attributes):
        self.names[name] = {"hide_name": 0, "bits": list(bits), "attributes": attributes}

    def cell(self, name, kind, parameters, ways, **ports):
        """`ways` has i or o for each port, in the order they are given. The name is changed if something has it: a net that went through Yosys again counts its bits from the start, so an
        earlier gate can have the same number."""
        while name in self.cells or name in self.names:
            name += "_"
        self.cells[name] = {"hide_name": 0, "type": kind, "parameters": parameters, "attributes": {}, "connections": {k: list(v) for k, v in ports.items()},
                            "port_directions": {k: "input" if w == "i" else "output" for k, w in zip(ports, ways)}}

    def gate(self, kind, a, b=None) -> int:
        """One bit out of a comparison or a logic gate of whole signals."""
        y, n = self.bits(1), f"kx_g{self.last}"
        size = {"A_SIGNED": 0, "A_WIDTH": len(a), "Y_WIDTH": 1}
        if b is None:
            self.cell(n, kind, size, "io", A=a, Y=y)
        else:
            self.cell(n, kind, {**size, "B_SIGNED": 0, "B_WIDTH": len(b)}, "iio", A=a, B=b, Y=y)
        return y[0]

    def both(self, *some) -> object:
        some = [b for b in some if b != "1"]
        out = some[0] if some else "1"
        for b in some[1:]:
            out = self.gate("$logic_and", [out], [b])
        return out

    def no(self, bit):
        return {"0": "1", "1": "0"}.get(bit) or self.gate("$logic_not", [bit])

    def age(self, name, n) -> list:
        """A register that counts the first `n` cycles by filling with ones: its bit i is 0 in cycles 0 to i, and 1 for ever after."""
        q = self.bits(n)
        self.wire(name, q, init="0" * n)
        self.cell(name + "_ff", "$ff", {"WIDTH": n}, "io", D=["1", *q[:-1]], Q=q)
        return q

    def check(self, name, kind, a, en):
        assert name not in self.cells and name not in self.names, name  # its answer is found by this name
        self.cell(name, "$" + kind, {}, "ii", A=[a], EN=[en])
        self.cells[name]["attributes"]["keep"] = 1

    # --- asking it

    def registers(self) -> dict:
        """The cells that hold a value from cycle to cycle."""
        return {n: c for n, c in self.cells.items() if FF.match(c["type"]) and "Q" in c["connections"]}

    def memories(self) -> dict:
        """Name -> its $mem_v2 cell."""
        return {re.sub(r"^\\", "", _text(c["parameters"].get("MEMID", n))): c for n, c in self.cells.items() if c["type"] == "$mem_v2"}

    def clocks(self) -> set:
        """Every (bit, rising) that something in the design changes on."""
        out = set()
        for c in self.cells.values():
            p, w = c["parameters"], c["connections"]
            if FF.match(c["type"]) and "CLK" in w:
                out.add((w["CLK"][0], bool(number(p.get("CLK_POLARITY", 1)))))
            if c["type"] == "$mem_v2":
                for side in ("RD", "WR"):
                    on, up = number(p[f"{side}_CLK_ENABLE"]), number(p[f"{side}_CLK_POLARITY"])
                    out |= {(b, bool(up >> i & 1)) for i, b in enumerate(w[f"{side}_CLK"]) if on >> i & 1}
        return out

    def name_of(self, bit) -> str:
        return next((n for n, w in sorted(self.names.items(), key=lambda x: (HIDDEN.search(x[0]) is not None, x[0].count("."), len(x[0]))) if bit in w["bits"]), f"wire {bit}")

    def inside(self, cell) -> str:
        """The block that a cell came from, u_a.u_b, or "" for the top."""
        plain = re.sub(r"^\$flatten\\?", "", cell).replace("\\", "")
        return next((s for s in self.scopes if plain.startswith(s + ".")), "")

    def shown(self) -> dict:
        """Name -> bits of every signal with a name of the design's own."""
        return {n: w["bits"] for n, w in self.names.items() if not w.get("hide_name") and not HIDDEN.search(n)}

    def causes(self, bits, steps=1) -> list:
        """The bits that these are worked out from, the nearest first: back to the registers, and `steps` registers further."""
        makes = self.makers()
        order, seen, now, later = [], set(), [b for b in bits if isinstance(b, int)], []
        while now or later and steps > 0:
            if not now:
                now, later, steps = later, [], steps - 1
            b = now.pop(0)
            if b in seen:
                continue
            seen.add(b)
            order.append(b)
            c = makes.get(b)
            if c and c["type"] != "$initstate":
                goes = later if FF.match(c["type"]) or c["type"].startswith("$mem") else now
                goes += [x for k, w in c["connections"].items() if c["port_directions"].get(k) == "input" and k not in ("CLK", "RD_CLK", "WR_CLK") for x in w if isinstance(x, int)]
        return order

    def only(self, bits):
        """The part of the design that these bits depend on, over any number of cycles. A question about them has the same answer there, and is asked faster.
        A register's starting value is kept with the name that has it, also when only some of its bits matter."""
        need = set(self.causes(bits, 1 << 30))
        out = copy.copy(self)
        cells = {n: c for n, c in self.cells.items() if any(b in need for k, w in c["connections"].items() if c["port_directions"].get(k) == "output" for b in w)}
        need |= {b for c in cells.values() for w in c["connections"].values() for b in w}
        whole = lambda w: all(b in need for b in w["bits"] if isinstance(b, int))           # noqa: E731
        ports = {n: p for n, p in self.ports.items() if p["direction"] == "input" or whole(p)}
        out.m = {**self.m, "cells": cells, "ports": ports, "netnames": {n: w for n, w in self.names.items() if n in ports or whole(w) or "init" in w.get("attributes", {}) and any(b in need for b in w["bits"])}}
        out.cells, out.names, out.ports = cells, out.m["netnames"], ports
        return out

    def makers(self) -> dict:
        return {b: c for c in self.cells.values() for k, w in c["connections"].items() if c["port_directions"].get(k) == "output" for b in w if isinstance(b, int)}

    def named(self, bits, most=24) -> list:
        """The design's names for these bits, in their order, one name for each signal."""
        by, out, had = {}, [], set()
        for n, w in sorted(self.shown().items(), key=lambda x: (x[0].count("."), len(x[0]))):
            for b in w:
                by.setdefault(b, []).append(n)
        for b in bits:
            for n in by.get(b, [])[:1]:
                w = tuple(self.names[n]["bits"])
                if w not in had:
                    had.add(w)
                    out.append(n)
                    if len(out) >= most:
                        return out
        return out


def _text(value) -> str:
    return value if isinstance(value, str) else str(value)
