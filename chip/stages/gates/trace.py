"""From a gate back to the line it came from.

Yosys keeps the line of everything up to the last step. There ABC throws the logic between two registers away and builds it anew, and says nothing about where a new
gate came from. So the lines are found again here, in three ways, each of which is right or gives no answer:

  same     the gate computes the same as (or the opposite of) something in the netlist before ABC, which still has its line. Compared on thousands of random inputs
  only     it doesn't, but everything between the signals it is made of and the signals it helps to make came from one line
  signal   it only makes a register's or an input's signal stronger, or turns it around: then it belongs to that signal

What is left was made from several lines at once. It is counted as such, with those lines, and never shared out among them."""
from __future__ import annotations

import random
import re
from dataclasses import dataclass, field
from typing import NamedTuple, Optional

from .cells import compiled

ROUNDS = 4096
MASK = (1 << ROUNDS) - 1
SEEN = 24                                                               # a signal must differ from a constant in at least this many inputs before a match counts
MOST = 3000                                                             # gates looked at around one gate
DOES = {"$_NOT_": "!A", "$_BUF_": "A", "$_AND_": "A&B", "$_NAND_": "!(A&B)", "$_OR_": "A|B", "$_NOR_": "!(A|B)", "$_XOR_": "A^B", "$_XNOR_": "!(A^B)", "$_ANDNOT_": "A&!B", "$_ORNOT_": "A|!B",
        "$_MUX_": "(!S&A)|(S&B)", "$_NMUX_": "!((!S&A)|(S&B))", "$_AOI3_": "!((A&B)|C)", "$_OAI3_": "!((A|B)&C)", "$_AOI4_": "!((A&B)|(C&D))", "$_OAI4_": "!((A|B)&(C|D))"}


class Place(NamedTuple):
    """A line of the design. `memory` names the memory whose cells these are."""
    file: str
    line: int
    memory: Optional[str] = None


@dataclass
class Gate:
    name: str
    type: str
    area: float
    kind: str                                                           # logic, register, latch, memory, block or macro
    pins: dict                                                          # pin: [bits]
    outs: tuple
    does: dict = field(default_factory=dict)
    places: frozenset = frozenset()
    how: str = ""
    label: str = ""                                                     # for a register: its signal and bit


class Net:
    """One module's netlist as gates, and which gate drives and which gates read each bit."""

    def __init__(self, mod, library, blocks):
        self.mod, self.gates, self.driver, self.readers = mod, [], {}, {}
        for name, c in mod["cells"].items():
            if c["type"] in ("$scopeinfo",):
                continue
            t, ports = c["type"], c["connections"]
            cell = library.cells.get(t)
            if t in DOES:
                g = Gate(name, t, 0.0, "logic", ports, ("Y",), {"Y": DOES[t]})
            elif cell:
                outs = tuple(p for p, way in cell.pins.items() if way == "output" and p in ports)
                g = Gate(name, t, cell.area, "logic" if cell.kind == "other" else cell.kind, ports, outs, cell.does if cell.kind == "logic" else {})
            else:
                memory = t == "$mem_v2" or t.startswith("memory_") and "MEMID" in c["parameters"]
                ways = {"RD_DATA": "output"} if memory else c.get("port_directions", {})
                g = Gate(name, t, 0.0, "macro" if memory else "block" if t in blocks else "unknown", ports, tuple(p for p, way in ways.items() if way != "input"))
            i = len(self.gates)
            self.gates.append(g)
            for p, bits in ports.items():
                for k, b in enumerate(bits):
                    if not isinstance(b, int):
                        continue
                    if p in g.outs:
                        self.driver[b] = (i, p, k)
                    else:
                        self.readers.setdefault(b, []).append((i, p, k))
        self.inputs = {b: (n, k) for n, p in mod["ports"].items() if p["direction"] != "output" for k, b in enumerate(p["bits"]) if isinstance(b, int)}
        self.outputs = {}
        for n, p in mod["ports"].items():
            if p["direction"] != "input":
                for k, b in enumerate(p["bits"]):
                    self.outputs.setdefault(b, []).append((n, k))
        self.order, self.looped = self.sort()

    def comb(self, i):
        return bool(self.gates[i].does)

    def sort(self):
        """The gates that compute, each after the ones it reads. What is left over is in a loop, or behind one."""
        need, ready, order = {}, [], []
        for i, g in enumerate(self.gates):
            if g.does:
                need[i] = sum(1 for p, bits in g.pins.items() if p not in g.outs for b in bits if b in self.driver and self.comb(self.driver[b][0]))
                if not need[i]:
                    ready.append(i)
        while ready:
            i = ready.pop()
            order.append(i)
            for p in self.gates[i].outs:
                for b in self.gates[i].pins.get(p, []):
                    for j, _, _ in self.readers.get(b, []):
                        if j in need and need[j]:
                            need[j] -= 1
                            if not need[j]:
                                ready.append(j)
        return order, sorted(set(need) - set(order))

    def ends(self):
        """Every bit that isn't computed here but comes from somewhere: {bit: a name that both netlists have for it}."""
        out = {b: ("input", *at) for b, at in self.inputs.items()}
        for b, (i, p, k) in self.driver.items():
            if not self.comb(i):
                out[b] = ("cell", self.gates[i].name, p, k)
        return out

    def played(self, seed):
        """Every bit's value on ROUNDS random inputs, and which ends it depends on. `seed(end)` gives an end's value and its number."""
        value, on = {"0": 0, "1": MASK, "x": 0, "z": 0}, {}
        for b, end in self.ends().items():
            value[b], bit = seed(end)
            on[b] = 1 << bit
        for i in self.order:
            g = self.gates[i]
            v = {p: value.get(bits[0], 0) for p, bits in g.pins.items() if p not in g.outs and bits}
            dep = 0
            for p, bits in g.pins.items():
                if p not in g.outs and bits:
                    dep |= on.get(bits[0], 0)
            for p in g.outs:
                if p in g.does and g.pins.get(p):
                    b = g.pins[p][0]
                    value[b], on[b] = compiled(g.does[p])(v, MASK) & MASK, dep
        return value, on


def seeds():
    """Random values for the ends, the same for one end in both netlists. Some are mostly 0 or mostly 1, so that wide ands and ors change too."""
    rng, given = random.Random(1), {}

    def seed(end):
        if end not in given:
            a, b, c = (rng.getrandbits(ROUNDS) for _ in range(3))
            block = ROUNDS // 4                                         # a quarter of the rounds each: even, rarely 1, rarely 0, and few ends that change at all
            part = lambda x, i: (x & ((1 << block) - 1)) << i * block   # noqa: E731
            given[end] = part(a, 0) | part(a >> block & b & c, 1) | part(a >> 2 * block | b >> block | c, 2) | part(a >> 3 * block | b >> 2 * block, 3), len(given)
        return given[end]
    return seed


def trace(before, after, places_of, owner):
    """Give each gate of `after` its places. `places_of(gate)` gives those of a gate of `before` from its own line, or nothing; `owner(net, index)` those of a
    register or another end, from its signal."""
    # What Yosys made without saying from which line serves something that has one: a register's enable, for instance
    own = {i: frozenset(places_of(g)) for i, g in enumerate(before.gates) if g.does}
    for i in reversed(before.order):
        if own[i]:
            continue
        served = set()
        for p in before.gates[i].outs:
            for b in before.gates[i].pins[p]:
                for j, _, _ in before.readers.get(b, []):
                    served.add(own[j] if j in own else owner(before, j))
        if len(served) == 1:
            own[i] = next(iter(served))
    seed = seeds()
    was, was_on = before.played(seed)
    now, now_on = after.played(seed)
    table = {}
    for i in before.order:
        for p in before.gates[i].outs:
            b = before.gates[i].pins[p][0]
            table.setdefault(min(was[b], MASK ^ was[b]), []).append((was[b], b, i))
    ends = {}
    for b, end in before.ends().items():
        ends.setdefault(min(was[b], MASK ^ was[b]), (b, end))
    twin = {}                                                           # a bit of `after`: the bits of `before` that say the same
    end_of = {b: end for b, end in after.ends().items()}
    back = {end: b for b, end in before.ends().items()}
    for b, end in end_of.items():
        if end in back:
            twin[b] = [back[end]]

    def busy(v):
        ones = bin(v).count("1")
        return min(ones, ROUNDS - ones) >= SEEN

    for i in after.order:
        g = after.gates[i]
        found, how = [], ""
        for p in g.outs:
            if not g.pins.get(p):
                continue
            b = g.pins[p][0]
            v = now[b]
            if not busy(v):
                continue
            got = [(x, bit, j) for x, bit, j in table.get(min(v, MASK ^ v), []) if not now_on[b] & ~was_on[bit]]
            alike = [x for x in got if x[0] == v] or got
            if alike:
                twin[b] = [bit for _, bit, _ in alike]
                found += [own[j] for _, _, j in alike]
                how = "same"
            elif min(v, MASK ^ v) in ends:
                bit, end = ends[min(v, MASK ^ v)]
                twin[b] = [bit]
                found.append(owner(before, before.driver[bit][0]) if bit in before.driver else owner(before, bit, True))
                how = "signal"
        if how:
            g.places, g.how = frozenset().union(*found), how
    for i in after.order:
        g = after.gates[i]
        if not g.how:
            g.places, g.how = between(before, after, i, twin, own), "only"
    for i, g in enumerate(after.gates):
        if not g.does:
            g.places, g.how = owner(after, i), "signal"


def between(before, after, i, twin, own):
    """The places of everything in `before` that could have become gate i of `after`: what lies between the signals it is made of and those it helps to make."""
    starts, seen, todo = set(), {i}, [i]
    while todo:                                                         # back to signals that both netlists have
        g = after.gates[todo.pop()]
        for p, bits in g.pins.items():
            if p in g.outs:
                continue
            for b in bits:
                if b in twin:
                    starts.update(twin[b])
                elif b in after.driver and after.driver[b][0] not in seen:
                    seen.add(after.driver[b][0])
                    todo.append(after.driver[b][0])
        if len(seen) > MOST:
            return frozenset()
    stops, seen, todo = set(), {i}, [i]
    while todo:                                                         # and on to those
        g = after.gates[todo.pop()]
        for p in g.outs:
            for b in g.pins.get(p, []):
                if b in twin:
                    stops.update(twin[b])
                    continue
                for n, k in after.outputs.get(b, []):
                    stops.add(before.mod["ports"][n]["bits"][k])
                for j, pin, k in after.readers.get(b, []):
                    if after.comb(j):
                        if j not in seen:
                            seen.add(j)
                            todo.append(j)
                    else:
                        there = before.mod["cells"].get(after.gates[j].name)
                        if there:
                            stops.add(there["connections"][pin][k])
        if len(seen) > MOST:
            return frozenset()
    places, seen, todo = set(), set(), [b for b in stops]
    while todo:
        b = todo.pop()
        if b in seen or b not in before.driver or (b in starts and b not in stops):
            continue
        seen.add(b)
        j = before.driver[b][0]
        if not before.comb(j):
            continue
        places |= own[j] or {None}
        for p, bits in before.gates[j].pins.items():
            if p not in before.gates[j].outs:
                todo += bits
        if len(seen) > MOST:
            return frozenset()
    return frozenset() if None in places else frozenset(places)


def ranges(text) -> list[tuple]:
    """Yosys's src attribute, file.sv:12.3-12.20|other.sv:4.1-4.9, as (file, line, column, last line, last column)."""
    out = []
    for piece in text.split("|"):
        m = re.fullmatch(r"(.*):(\d+)\.(\d+)-(\d+)\.(\d+)", piece)
        if m:
            out.append((m[1], *map(int, m.groups()[1:])))
    return out


def smallest(found) -> list[tuple]:
    """Of ranges inside one another, the inner ones: an if inside an always says more than the always."""
    inside = lambda a, b: a != b and a[0] == b[0] and (b[1], b[2]) <= (a[1], a[2]) and (a[3], a[4]) <= (b[3], b[4])      # noqa: E731
    return [b for b in dict.fromkeys(found) if not any(inside(a, b) for a in found)]
