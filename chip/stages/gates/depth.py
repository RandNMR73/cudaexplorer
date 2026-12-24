"""The slowest paths, as well as they can be known before anything is placed. ABC, the part of Yosys that chose the cells, can also time them, from the process's own
delay tables: it is asked for that here, once, on the finished gates of the whole design. No delay is worked out in this file.

What ABC leaves out, and the page says: every wire, a register's own delay and the time its input must be steady before the clock, and differences between the clock's
arrivals. Each path starts as if one small buffer drove it. Slack and a clock's limit need a timing tool, and are the Timing stage's."""
from __future__ import annotations

import re

from chipsuite import Refused

MOST = 400_000
SAID = re.compile(r"(\d+) :\s*(\d+)\s+(\d+) (\S+)\s+A =\s*([\d.]+)\s+D[rf] =\s*(-?\d+\.\d)")
PATH = re.compile(r"Path\s+(\d+) --\s+(\d+) :")


class Flat:
    """The whole design in one piece: each gate with the path of blocks that leads to it, and nets joined through the blocks' ports."""

    def __init__(self, nets, top):
        self.nets, self.over, self.gates, self.root, self.count = nets, {}, [], [], 0
        self.fixed = {}
        self.ports = self.go(top, "", None)
        self.driver, self.readers = {}, {}
        for i, (mod, path, j, pins) in enumerate(self.gates):
            g = nets[mod].gates[j]
            for p, bits in pins.items():
                for k, b in enumerate(bits):
                    b = pins[p][k] = self.find(b)
                    if b is not None and p in g.outs:
                        self.driver[b] = i
                    elif b is not None:
                        self.readers.setdefault(b, []).append(i)

    def new(self):
        self.root.append(len(self.root))
        return len(self.root) - 1

    def find(self, x):
        if x is None or isinstance(x, str):
            return x
        while self.root[x] != x:
            self.root[x] = self.root[self.root[x]]
            x = self.root[x]
        return self.fixed.get(x, x)

    def go(self, mod, path, given):
        net, here = self.nets[mod], {}

        def name(b):
            if not isinstance(b, str) and b not in here:
                here[b] = self.new()
            return here.get(b, b)
        ports = {}
        for p, x in net.mod["ports"].items():
            ports[p] = [name(b) for b in x["bits"]]
            for mine, theirs in zip(ports[p], (given or {}).get(p, [])):
                self.join(mine, theirs)
        for j, g in enumerate(net.gates):
            pins = {p: [name(b) for b in bits] for p, bits in g.pins.items()}
            if g.type in self.nets:
                self.go(g.type, f"{path}{g.name}.", pins)
            else:
                self.gates.append((mod, path, j, pins))
                if len(self.gates) > MOST:
                    raise Refused(f"over {MOST:,} gates")
        return ports

    def join(self, a, b):
        if isinstance(a, str) or isinstance(b, str):
            if isinstance(a, str) and isinstance(b, str):
                return
            x, text = (b, a) if isinstance(a, str) else (a, b)
            while self.root[x] != x:
                x = self.root[x]
            self.fixed[x] = text
            return
        x, y = a, b
        while self.root[x] != x:
            x = self.root[x]
        while self.root[y] != y:
            y = self.root[y]
        if x != y:
            self.root[x] = y
            if x in self.fixed:
                self.fixed[y] = self.fixed.pop(x)

    def gate(self, i):
        mod, _, j, _ = self.gates[i]
        return self.nets[mod].gates[j]

    def sorted(self):
        """The gates that compute, each after those it reads, and those left in a loop."""
        need, ready, order = {}, [], []
        for i in range(len(self.gates)):
            g = self.gate(i)
            if g.does:
                need[i] = sum(1 for p, bits in self.gates[i][3].items() if p not in g.outs for b in bits if b in self.driver and self.gate(self.driver[b]).does)
                if not need[i]:
                    ready.append(i)
        while ready:
            i = ready.pop()
            order.append(i)
            g = self.gate(i)
            for p in g.outs:
                for b in self.gates[i][3].get(p, []):
                    for j in self.readers.get(b, []):
                        if need.get(j):
                            need[j] -= 1
                            if not need[j]:
                                ready.append(j)
        return order, sorted(set(need) - set(order))


def blif(flat, order, ties) -> tuple[str, list]:
    """The gates for ABC: every register, memory and port is an end. The order is kept, because ABC names its gates by their place in it."""
    inside, ins, outs, lines = set(), {}, {}, []
    made = {flat.gates[i][3][p][0] for i in order for p in flat.gate(i).outs if flat.gates[i][3].get(p)}
    for i in order:
        g, pins = flat.gate(i), flat.gates[i][3]
        if g.type in ties:
            continue
        said = []
        for p, bits in pins.items():
            b = bits[0]
            said.append(f"{p}=n{b}")
            if p not in g.outs and b not in made:
                ins[b] = True
        lines.append((i, f".gate {g.type} {' '.join(said)}"))
        inside.add(i)
    for i in range(len(flat.gates)):
        if i not in inside:
            g = flat.gate(i)
            for p, bits in flat.gates[i][3].items():
                if p not in g.outs:
                    outs.update((b, True) for b in bits if b in made)
    for bits in flat.ports.values():
        outs.update((b, True) for b in map(flat.find, bits) if b in made)
    read = {b for i in inside for p, bits in flat.gates[i][3].items() if p not in flat.gate(i).outs for b in bits}
    outs.update((b, True) for b in made if b not in read)               # a gate whose signal nobody uses, such as one for a port left open
    constant = {b for i in order if flat.gate(i).type in ties for p in flat.gate(i).outs for b in flat.gates[i][3].get(p, [])}
    text = [".model whole", ".inputs " + " ".join(f"n{b}" for b in [*ins, *constant]), ".outputs " + " ".join(f"n{b}" for b in outs if b not in constant)]
    return "\n".join([*text, *(t for _, t in lines), ".end"]) + "\n", [i for i, _ in lines]


def run(job, flat, lib, out):
    """({gate of flat: picoseconds until its output is right}, ABC's own slowest path as gates of flat, the total), or a reason why not."""
    order, looped = flat.sorted()
    if looped:
        return None, looped
    p = lib.process
    text, rows = blif(flat, order, {t for t, _ in p.ties})
    if not rows:
        return {}, []
    (out / "whole.blif").write_text(text)
    for i, f in enumerate(lib.unzipped(out)):                           # ABC takes no spaces in a path, so the files get short names here
        (out / f"cells{i}.lib").unlink(missing_ok=True)
        (out / f"cells{i}.lib").symlink_to(f)
    if not (out / "constr").exists():
        (out / "constr").write_text(f"set_driving_cell {p.driver}\nset_load {p.load_ff}\n")
    read = [f"read_lib {'-m ' if i else ''}-w cells{i}.lib" for i in range(len(p.libs))]
    abc = str(job.tool("yosys")) + "-abc"
    ask = "; ".join([*read, "read_constr constr", "read_blif whole.blif", "stime -p", "stime -a"])
    code, _ = job.call(["/bin/sh", "-c", 'exec "$0" -c "$1" > times.txt 2>&1', abc, ask], 600, cwd=out)      # a line for each gate: too much for what a job keeps of a program's output
    said = (out / "times.txt").read_text(errors="replace")
    at, path = {}, []
    for line in said.splitlines():
        m = SAID.search(line)
        if not m:
            continue
        n, kind, when = int(m[1]), m[4], float(m[6])
        if line.startswith("Path"):
            path.append((n, kind, when))
        else:
            at[n] = (kind, float(m[5]), when)
    if code or len(at) != len(rows):
        raise RuntimeError(f"ABC timed {len(at)} of {len(rows)} gates: {said[-600:]}")
    first = min(at)
    when = {}
    for k, i in enumerate(rows):                                        # ABC gives each gate its place in the file as a number. The cell and its area must agree, for every one
        kind, area, t = at.get(first + k, ("", 0, 0))
        if kind != flat.gate(i).type or abs(area - flat.gate(i).area) > 0.006:
            raise RuntimeError(f"ABC's gate {first + k} is a {kind} of {area}, not the {flat.gate(i).type} of {flat.gate(i).area} it should be")
        when[i] = t
    return when, [rows[n - first] for n, kind, _ in path if n >= first and kind != "pi"]


def ends_of(flat, when):
    """Every place a path can end, latest first: (picoseconds, the gate that ends it, the gate of the register, memory or None for a port, its pin, the bit)."""
    out = []
    for i in range(len(flat.gates)):
        g = flat.gate(i)
        if g.does:
            continue
        for p, bits in flat.gates[i][3].items():
            if p not in g.outs:
                out += [(when[flat.driver[b]], flat.driver[b], i, p, k) for k, b in enumerate(bits) if flat.driver.get(b) in when]
    for name, bits in flat.ports.items():
        out += [(when[flat.driver[b]], flat.driver[b], None, name, k) for k, b in enumerate(map(flat.find, bits)) if flat.driver.get(b) in when]
    return sorted(out, key=lambda e: (-e[0], str(e[2:])))


def back(flat, when, last):
    """The gates of the path that ends at `last`, first one first: at each gate, on to the input that is right last."""
    path, i = [], last
    while i is not None:
        path.append(i)
        g = flat.gate(i)
        came = [flat.driver[b] for p, bits in flat.gates[i][3].items() if p not in g.outs for b in bits if flat.driver.get(b) in when]
        i = max(came, key=lambda j: (when[j], -j), default=None)
    return path[::-1]


def start_of(flat, first, when):
    """Where a path begins: the ends its first gate reads, as (gate or None, pin or port, bit)."""
    out, g = [], flat.gate(first)
    for p, bits in flat.gates[first][3].items():
        if p in g.outs:
            continue
        for b in bits:
            i = flat.driver.get(b)
            if i is not None and i not in when:
                q = next((q, k) for q, x in flat.gates[i][3].items() if q in flat.gate(i).outs for k, y in enumerate(x) if y == b)
                out.append((i, *q))
            elif i is None and isinstance(b, int):
                out += [(None, n, k) for n, x in flat.ports.items() for k, y in enumerate(map(flat.find, x)) if y == b]
    return out
