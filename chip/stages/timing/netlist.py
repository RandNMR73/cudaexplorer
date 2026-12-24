"""A netlist as one flat list of cells and the nets between them, from Yosys's JSON of the gates or from the Verilog that OpenROAD writes after routing, and what each cell does, from the
process's Liberty file. A net is a number. The constants are the texts "0", "1" and "x"."""
from __future__ import annotations

import gzip
import re
from dataclasses import dataclass, field
from pathlib import Path

from chipsuite import Refused

from .names import plain


@dataclass
class Flat:
    cells: dict = field(default_factory=dict)                           # name: (type, {pin: [net]})
    ports: dict = field(default_factory=dict)                           # name: (input or output, [net], the number of its first bit)
    count: int = 0
    nested: bool = False                                                # whether u/_12_ is _12_ in the block u, or one name: a layout makes one piece of all blocks

    def joined(self, outputs) -> tuple:
        """({net: (cell, pin, bit)}, {net: [(cell, pin, bit)]}): who drives each net and who reads it. `outputs(type)` gives a cell's output pins."""
        driver, readers = {}, {}
        for name, (kind, pins) in self.cells.items():
            outs = outputs(kind)
            for pin, nets in pins.items():
                for k, n in enumerate(nets):
                    if isinstance(n, int):
                        if pin in outs:
                            driver[n] = (name, pin, k)
                        else:
                            readers.setdefault(n, []).append((name, pin, k))
        return driver, readers


def from_gates(modules, top, spelled) -> Flat:
    """`spelled` has each cell's name as gates.v writes it: Names.spelled."""
    flat, same = Flat(nested=True), {}

    def first(n):
        while n in same:
            n = same[n]
        return n

    def join(a, b):
        """Two names of one wire. A constant stands for both."""
        a, b = first(a), first(b)
        if a != b:
            same[a if isinstance(a, int) else b] = b if isinstance(a, int) else a

    def fresh():
        flat.count += 1
        return flat.count

    def walk(module, path, given):
        m, nets = modules[module], {}
        for name, p in m["ports"].items():
            for b, n in zip(p["bits"], given.get(name, [])):
                if not isinstance(b, int):                              # an output that is always the same
                    if isinstance(n, int) and b in "01":
                        join(n, b)
                elif nets.setdefault(b, n) != n:
                    join(nets[b], n)

        def net(b):
            if not isinstance(b, int):
                return "x" if b == "z" else b
            if b not in nets:
                nets[b] = fresh()
            return nets[b]
        for name, c in m["cells"].items():
            if c["type"] == "$scopeinfo":
                continue
            pins = {p: [net(b) for b in bits] for p, bits in c["connections"].items()}
            if c["type"] in modules:
                walk(c["type"], plain(path + spelled[module][name]) + "/", pins)
            else:
                flat.cells[plain(path + spelled[module][name])] = (c["type"], pins)
        return net
    net = walk(top, "", {})
    for name, p in modules[top]["ports"].items():
        flat.ports[name] = (p["direction"], [first(net(b)) for b in p["bits"]], p.get("offset", 0))
    if same:
        flat.cells = {n: (kind, {p: [first(b) for b in bits] for p, bits in pins.items()}) for n, (kind, pins) in flat.cells.items()}
    return flat


WORD = re.compile(r'"(?:[^"\\]|\\.)*"|' + r"//[^\n]*|/\*.*?\*/|\(\*.*?\*\)|\\(\S+)|(\d+'[bh][0-9a-fA-FxXzZ_]+)|([A-Za-z_][\w$]*)|(\d+)|([^\s])", re.S)


def without(text, kinds) -> str:
    """The same netlist without the cells of these kinds: memories left whole, which OpenROAD has neither a shape nor a time for. The wires stay, so those that a memory drives have no driver,
    and no path is made up for them."""
    out, begin, skip, last = [], 0, False, ""
    for m in WORD.finditer(text):
        w = m[1] or m[0]
        if skip and w == ";":
            skip, begin = False, m.end()
        elif not skip and w in kinds and last != "module":
            out.append(text[begin:m.start()])
            skip = True
        last = w
    return "".join(out) + text[begin:]


def from_verilog(text, top) -> Flat:
    """The structural Verilog of write_verilog: one module of ports, wires, a few assigns and cells with named pins."""
    words = []
    for m in WORD.finditer(text):
        if m[1] is not None:
            words.append(("name", m[1]))
        elif m[2] or m[4]:
            words.append(("number", m[2] or m[4]))
        elif m[3]:
            words.append(("name", m[3]))
        elif m[5]:
            words.append(("sign", m[5]))
    at, flat, wide, nets, same = 0, Flat(), {}, {}, {}

    def parent(n):
        while isinstance(n, int) and same.get(n, n) != n:
            n = same[n]
        return n

    def net(name, bit=None):
        key = (name, bit)
        if key not in nets:
            flat.count += 1
            nets[key] = flat.count
        return nets[key]

    def bits(name):
        if name in wide:
            a, b = wide[name]
            return [net(name, k) for k in range(min(a, b), max(a, b) + 1)]
        return [net(name)]

    def take(sign=None):
        nonlocal at
        w = words[at]
        if sign and w != ("sign", sign):
            raise Refused(f"The routed netlist has {w[1]!r} where {sign!r} was expected, so it can't be followed.")
        at += 1
        return w

    def value():
        """An expression, lowest bit first."""
        kind, w = take()
        if (kind, w) == ("sign", "{"):
            parts = [value()]
            while words[at] == ("sign", ","):
                take()
                parts.append(value())
            take("}")
            return [b for p in reversed(parts) for b in p]
        if kind == "number":
            m = re.fullmatch(r"(\d+)'([bh])([0-9a-fA-FxXzZ_]+)", w)
            if not m:
                raise Refused(f"The routed netlist has the number {w}, which can't be followed.")
            digits = m[3].replace("_", "").lower().replace("z", "x")
            all_ = digits if m[2] == "b" else "".join("xxxx" if d == "x" else f"{int(d, 16):04b}" for d in digits)
            return list(reversed(all_.rjust(int(m[1]), "0")[-int(m[1]):]))
        if words[at] == ("sign", "["):
            take()
            a = b = int(take()[1])
            if words[at] == ("sign", ":"):
                take()
                b = int(take()[1])
            take("]")
            return [net(w, k) for k in range(min(a, b), max(a, b) + 1)]
        return bits(w)

    def range_():
        if words[at] != ("sign", "["):
            return None
        take()
        a = int(take()[1])
        take(":")
        b = int(take()[1])
        take("]")
        return a, b
    top = plain(top)
    while at < len(words) and (words[at] != ("name", "module") or plain(words[at + 1][1]) != top):
        at += 1
    if at >= len(words):
        raise Refused(f"The routed netlist has no module {top}.")
    while words[at] != ("sign", ";"):
        at += 1
    take()
    ways = {}
    while words[at] != ("name", "endmodule"):
        kind, w = take()
        if w in ("input", "output", "inout", "wire"):
            size = range_()
            while True:
                name = take()[1]
                if size:
                    wide[name] = size
                if w != "wire":
                    ways[name] = (w, min(size) if size else 0)
                if take()[1] == ";":
                    break
        elif w == "assign":
            left = value()
            take("=")
            right = value()
            take(";")
            for a, b in zip(left, right):
                a, b = parent(a), parent(b)
                if a != b:
                    same[a if isinstance(a, int) else b] = b if isinstance(a, int) else a
        else:
            cell = w
            if words[at] == ("sign", "#"):                              # a memory's parameters: nothing here needs them
                take()
                depth = 0
                while True:
                    kind, w = take()
                    depth += {"(": 1, ")": -1}.get(w, 0) if kind == "sign" else 0
                    if not depth:
                        break
            name, pins = take()[1], {}
            take("(")
            while words[at] != ("sign", ")"):
                if words[at] == ("sign", ","):
                    take()
                take(".")
                pin = take()[1]
                take("(")
                pins[pin] = [] if words[at] == ("sign", ")") else value()
                take(")")
            take(")")
            take(";")
            flat.cells[name] = (cell, pins)
    for name, (way, low) in ways.items():
        flat.ports[name] = (way, [parent(n) for n in bits(name)], low)
    flat.cells = {n: (t, {p: [parent(b) for b in x] for p, x in pins.items()}) for n, (t, pins) in flat.cells.items()}
    return flat


# --- what a cell does

@dataclass
class Does:
    """A cell's behaviour. For one that keeps a value: `keeps` is the name inside it, `next` what it takes at the clock's edge, `clock`, `clear` and `preset` when."""
    outs: dict = field(default_factory=dict)                            # output pin: its function's text
    kind: str = "logic"                                                 # logic, register, latch or other
    keeps: tuple = ()
    next: str = ""
    clock: str = ""
    clear: str = ""
    preset: str = ""


def text_of(files, wanted) -> dict:
    """{cell: its text} for the cells in `wanted`, out of Liberty files."""
    out = {}
    for f in files:
        text = gzip.open(f, "rt").read() if str(f).endswith(".gz") else Path(f).read_text()
        at = [(m.start(), m[1]) for m in re.finditer(r'^\s*cell\s*\(\s*"?([^")\s]+)"?\s*\)', text, re.M)]
        for (a, name), (b, _) in zip(at, [*at[1:], (len(text), "")]):
            if name in wanted:
                out[name] = text[a:b]
    return out


def behaviour(files, wanted) -> dict:
    """{cell: Does} from the text of the library."""
    out = {}
    for name, text in text_of(files, wanted).items():
        d = out[name] = Does()
        get = lambda body, k: (re.search(rf'\b{k}\s*:\s*"([^"]*)"', body) or ["", ""])[1]                # noqa: E731
        m = re.search(r'\b(ff|latch)\s*\(\s*"?(\w+)"?\s*,\s*"?(\w+)"?\s*\)\s*\{([^{}]*)\}', text)
        if m:
            d.kind, d.keeps = "register" if m[1] == "ff" else "latch", (m[2], m[3])
            d.next, d.clock = get(m[4], "next_state" if m[1] == "ff" else "data_in"), get(m[4], "clocked_on" if m[1] == "ff" else "enable")
            d.clear, d.preset = get(m[4], "clear"), get(m[4], "preset")
        elif re.search(r"\b(ff_bank|latch_bank|statetable)\s*\(", text):
            d.kind = "other"
        for m in re.finditer(r'\bpin\s*\(\s*"?([^")\s]+)"?\s*\)\s*\{', text):
            depth, own = 1, []                                          # the pin's own lines, without those of the groups in it
            for piece in re.finditer(r"[{}]|[^{}]+", text[m.end():]):
                if piece[0] == "{":
                    depth += 1
                elif piece[0] == "}":
                    depth -= 1
                    if not depth:
                        break
                elif depth == 1:
                    own.append(piece[0])
            own = "".join(own)
            if re.search(r'direction\s*:\s*"?output', own):
                f = get(own, "function")
                d.outs[m[1]] = f
                if not f or get(own, "three_state"):
                    d.kind = "other"
    return out
