"""What every wire of the gates did in a simulated run of the source, cycle by cycle.

The simulation knows the source's signals, not the gates' wires. But a chip's state is its registers and its inputs, and the gates have the same ones. So those are taken from the
recording, and every other wire is worked out from them with the cells' own functions. A wire's whole history is one big number with a bit for each cycle, so a cell is one line of
arithmetic for the whole run.

That also gives a check: the gates say what each register must hold in the next cycle, and the recording says what it did hold. If the recording were of another design, or a register had been
matched with the wrong signal, the two would differ.

Values are those just before each rising edge of the clock. What a wire does on the way there (a glitch) isn't seen."""
from __future__ import annotations

import array
import copy
import json
import re
import subprocess
import sys
from collections import defaultdict, deque
from pathlib import Path

from chipsuite import Refused, verilator
from chipsuite.verilog import bare, closed


class Recording:
    """Signals by cycle: `bits` is {name: width}, and `history(name)` one number for each bit of it."""

    def __init__(self, bits, ids, file, cycles):
        self.bits, self.ids, self.cycles = bits, ids, cycles
        self.changes = defaultdict(list)                                # {id: [(cycle, word, value)]}
        a = array.array("I")
        a.frombytes(file.read_bytes())
        if sys.byteorder == "big":
            a.byteswap()
        wanted = set(ids.values())
        for i in range(0, len(a) - 2, 3):
            k = a[i + 1] & 0xFFFF
            if k in wanted:
                self.changes[k].append((a[i], a[i + 1] >> 16, a[i + 2]))
        self.made = {}

    def history(self, name) -> list:
        if name not in self.made:
            n, width, now = self.cycles, self.bits[name], defaultdict(int)
            flips = [None] * width
            for cycle, word, value in self.changes.get(self.ids[name], ()):
                diff, now[word] = value ^ now[word], value
                while diff and cycle < n:
                    low = diff & -diff
                    k = 32 * word + low.bit_length() - 1
                    if k < width:
                        if flips[k] is None:
                            flips[k] = bytearray(n // 8 + 1)
                        flips[k][cycle >> 3] ^= 1 << (cycle & 7)
                    diff ^= low
            self.made[name] = [running(int.from_bytes(f, "little"), n) if f else 0 for f in flips]
        return self.made[name]


def running(flips, n) -> int:
    """From the cycles in which a bit turns over to its value in every cycle."""
    s = 1
    while s < n:
        flips ^= flips << s
        s <<= 1
    return flips & ((1 << n) - 1)


def held(one, keep, n) -> int:
    """A bit that becomes 1 in the cycles of `one`, stays as it was in those of `keep`, and is 0 after any other: like the carry through an adder."""
    s = 1
    while s < n:
        one |= keep & (one << s)
        keep &= keep << s
        s <<= 1
    return one & ((1 << n) - 1)


def ones(x) -> int:
    return bin(x).count("1")


# --- which recording

def of_bench(job, names) -> tuple:
    """(Recording, the way in it to the block, what it is) from the Simulate stage's run of the testbench."""
    build = verilator.rtl("build")
    got, _ = job.earlier("simulate")
    folder = build.home() / "runs" / str(got["data"].get("recording"))
    if not (folder / "run.json").is_file():
        raise Refused("The recording of the simulated run is gone: only the newest are kept. Run Simulate again.")
    note = json.loads((folder / "run.json").read_text())
    if not note.get("clock"):
        raise Refused("The simulated run was recorded without a clock, so there are no cycles to count changes in. Name the clock in chip.json and run Simulate again.")
    sites = note["sites"]
    bits, ids = {s["name"]: s["bits"] for s in sites}, {s["name"]: i for i, s in enumerate(sites)}
    wanted = [signal_of(c.label) for c in names.states.values()]
    ports = [n for n, p in names.modules[names.top]["ports"].items() if p["direction"] == "input"]
    clock = note["clock"].rpartition(".")[2]
    # the block may be anywhere in the testbench: it is where its inputs are, and most of its registers
    first = next((p for p in ports if p not in (job.design.clock, clock)), None)
    ways = {n[:-len(first)] for n in bits if n == first or n.endswith("." + first)} if first else {n.rpartition(".")[0] + "." for n in bits}
    ways = [w for w in ways if all(w + p in bits for p in ports if p not in (job.design.clock, clock))]
    score = lambda w: sum(w + a in bits or w + b in bits for a, _, b in wanted)                       # noqa: E731
    way = max(sorted(ways, key=len), key=score, default=None)
    if way is None:
        raise Refused(f"The simulated run has no block with the inputs of {names.top}, so nothing in it could be matched to the gates.")
    more = "" if note.get("whole", True) else ", cut short by the recording's limit"
    return Recording(bits, ids, folder / "record.bin", note["cycles"]), way, f"the run of {job.design.bench_top or 'the testbench'}, {note['cycles']:,} cycles{more}"


def of_program(job, names) -> tuple:
    """The same for a design that runs a program (design.py). Its own recording has only the signals its description names, so it is run again here with every register recorded."""
    d = job.design
    explain, rtl, build = map(verilator.rtl, ("explain", "design", "build"))
    target = (d.path.name if d.path.parent == rtl.DESIGNS else str(d.path)) + rtl.tail(d.parameters)
    way = way_to(d, d.top, names.top)
    if way is None:
        raise Refused(f"No block {names.top} was found inside {d.top}, so its registers can't be followed in the run.")
    path = d.inside(d.program)
    described, target = explain.pick(path, target)
    described.module.ROOT = build.source_root(described)
    loaded = described.ready().load(path, None, {}, None)
    mods = list(dict.fromkeys(m["name"] for f in d.files for m in d.modules[f]))
    whole = copy.copy(described)
    whole.other = {**described.other, "READABLE": mods}
    want, sites = {}, []
    size = sizes(names, (Path(job.earlier("gates")[1]) / "plain.v").read_text())
    for c in names.states.values():
        name, _, full = signal_of(c.label)
        want.setdefault(name, full)
    for p, x in names.modules[names.top]["ports"].items():
        if x["direction"] == "input" and p != d.clock:
            want.setdefault(p, p)
    for name in want:
        sites.append({"name": name, "path": f"{d.top}.{way}{in_a_row(name, size)}", "window": False})
    job.say("Running the program with every register recorded. The first time for each version of the files, a simulator is built…")
    lost = set()
    for _ in range(3):
        whole.sites = [s for s in sites if s["path"] not in lost]
        whole.ids = {s["name"]: i for i, s in enumerate(whole.sites)}
        try:
            got = build.simulate(whole, target, loaded, job.out / "run")
            break
        except (build.Failed, build.Unavailable) as err:
            gone = missing(job, build, whole, target, loaded)
            if not gone - lost:
                raise Refused(str(err)) from err
            lost |= gone
    else:
        raise Refused("The signals of this design couldn't be found in its simulator.")
    dumps = got.pop("dumps")
    wrong = described.module.check(loaded, dumps) if got["done"] and hasattr(described.module, "check") else None
    if wrong or not got["done"]:
        raise Refused(f"The program didn't run right, so its power would mean nothing: {wrong or 'it never finished'}.")
    bits = {s["name"]: got["bits"][str(i)] for i, s in enumerate(whole.sites)}
    r = Recording(bits, dict(whole.ids), job.out / "run" / "record.bin", got["cycles"])
    for f in (job.out / "run").iterdir():
        f.unlink()
    (job.out / "run").rmdir()
    return r, "", f"the run of {d.program}, {got['cycles']:,} cycles"


def missing(job, build, d, target, loaded) -> set:
    """Which of the signals asked for the simulator doesn't have: its own list, since the message with it is cut."""
    sim = build.built(d, target)
    if not sim:
        return set()
    plan = job.out / "plan"
    plan.write_text("".join(f"watch {i} {s['path']}\n" for i, s in enumerate(d.sites)))
    got = subprocess.run([str(sim), str(plan), str(job.out / "nothing.bin")], capture_output=True, text=True, timeout=120)
    plan.unlink()
    (job.out / "nothing.bin").unlink(missing_ok=True)
    try:
        return set(json.loads(got.stdout.strip().splitlines()[-1]).get("missing", []))
    except (ValueError, IndexError):
        return set()


def way_to(d, top, wanted):
    """"chip." when `wanted` is the block called chip in `top`. "" when they are the same, None when it isn't there."""
    if top == wanted:
        return ""
    texts = {m["name"]: (f, m) for f in d.files for m in d.modules[f]}
    todo, seen = deque([(top, "")]), {top}
    while todo:
        name, way = todo.popleft()
        file, m = texts[name]
        text = bare((d.path / file).read_text())
        start = re.search(rf"\bmodule\s+{re.escape(name)}\b", text)
        text = text[start.end():] if start else text
        end = re.search(r"\bendmodule\b", text)
        text = text[:end.start()] if end else text
        for used in m["uses"]:
            for x in re.finditer(rf"(?<![\w.$]){re.escape(used)}\s*(#\s*\()?", text):
                at = closed(text, x.end() - 1) if x[1] else x.end()
                inst = re.compile(r"\s*([A-Za-z_]\w*)\s*\(").match(text, at)
                if inst:
                    if used == wanted:
                        return f"{way}{inst[1]}."
                    if used not in seen and used in texts:
                        seen.add(used)
                        todo.append((used, f"{way}{inst[1]}."))
                    break
    return None


def signal_of(label) -> tuple:
    """("count", 3, "count[3]") from count[3]: the signal, the bit, and the whole, which is a signal itself when it is one bit of an array."""
    m = re.fullmatch(r"(.*)\[(\d+)\]", label)
    return (m[1], int(m[2]), label) if m else (label, 0, label)


def sizes(names, text) -> dict:
    """{array: the size of each of its dimensions}. The registers' names show the least each can be, since some may be gone. `text` is the design in plain Verilog, where the array is one long
    register: that gives the number of elements, and so the last dimension of two. A wrong size would point at wrong elements, which the check against the gates finds."""
    out, bits = {}, {}
    for c in names.states.values():
        name, bit, _ = signal_of(c.label)
        base, index = name.split("[")[0], [int(x) for x in re.findall(r"\[(\d+)\]", name)]
        if index:
            was = out.setdefault(base, [0] * len(index))
            bits[base] = max(bits.get(base, 0), bit + 1)
            for i, k in enumerate(index[:len(was)]):
                was[i] = max(was[i], k + 1)
    for base, least in out.items():
        whole = {int(x) + 1 for x in re.findall(rf"\[(\d+):0\] \\?{re.escape(base.split('.')[-1])} ;", text)}
        if len(least) == 2 and len(whole) == 1:
            elements, over = divmod(whole.pop(), bits[base])
            if not over and elements % least[0] == 0 and elements // least[0] >= least[1]:
                least[1] = elements // least[0]
    return out


def in_a_row(name, size) -> str:
    """a[2][1] as the simulator counts: a[17], with 8 in a row."""
    base, index = name.split("[")[0], [int(x) for x in re.findall(r"\[(\d+)\]", name)]
    if len(index) < 2:
        return name
    k = 0
    for i, n in zip(index, size[base]):
        k = k * n + i
    return f"{base}[{k}]"


# --- every wire

class Wires:
    """{net: its value in each cycle}, and how each came to be known."""

    def __init__(self, flat, names, does, compiled, recording, way, clock):
        self.flat, self.names, self.does, self.rec, self.n = flat, names, does, recording, recording.cycles
        self.all = (1 << self.n) - 1
        self.value, self.how = {"0": 0, "1": self.all}, {}              # how: recorded, worked out
        self.compiled, self.lost, self.wrong, self.compared, self.differ = compiled, [], [], 0, 0
        self.driver, self.readers = flat.joined(lambda t: does[t].outs if t in does else self.box_outs(t))
        self.clocks = self.clocked_by(clock)
        self.memories = {c.name: Memory(c, flat.cells[c.name]) for c in names.macros if c.name in flat.cells and not names.clocked_reads(c.name)}
        self.inputs_found, self.inputs = 0, 0
        for port, (direction, nets, _) in flat.ports.items():
            if direction == "input" and port != clock:
                self.inputs += len(nets)
                if way + port in recording.bits:
                    for net, v in zip(nets, recording.history(way + port)):
                        self.give(net, v, "recorded")
                        self.inputs_found += 1
        self.bits = [n for n, c in names.states.items() if n in flat.cells]
        self.trusted = {n: self.inside(n, self.recorded(names.states[n].label, way)) for n in self.bits}
        for n, v in self.trusted.items():
            if v is not None:
                self.put(n, v)
        self.spread()
        bad = self.check()
        if bad:                                                         # what the recording says of these can't be it: work them out as well, if that can be done
            self.value = {k: v for k, v in self.value.items() if k not in self.driver}
            self.how = {k: h for k, h in self.how.items() if k not in self.driver}
            for n, v in self.trusted.items():
                self.trusted[n] = v = None if n in bad else v
                if v is not None:
                    self.put(n, v)
            self.spread()
        self.from_names(way)

    @staticmethod
    def box_outs(kind):
        return {"RD_DATA"} if kind.startswith("memory_") else ()

    def give(self, net, v, how):
        if isinstance(net, int) and net not in self.value:
            self.value[net], self.how[net] = v, how

    def recorded(self, label, way):
        name, k, full = signal_of(label)
        if self.rec.bits.get(way + name, 0) > k:
            return self.rec.history(way + name)[k]
        if self.rec.bits.get(way + full) == 1:
            return self.rec.history(way + full)[0]
        return None

    def inside(self, n, v):
        """What the register holds, from the signal its name is of. The two are opposites when the name belongs to an inverted output, or to the wire after an inverter; not when both are so."""
        return v if v is None or self.positive(n) != self.names.states[n].flipped else self.all ^ v

    def put(self, cell, v, how="recorded"):
        """What a register holds, onto its outputs."""
        kind, pins = self.flat.cells[cell]
        d = self.does[kind]
        for pin, f in d.outs.items():
            if pins.get(pin):
                self.give(pins[pin][0], v if not d.keeps or f == d.keeps[0] else self.all ^ v, how)

    def clocked_by(self, clock) -> dict:
        """{register: +1 when it takes its value at the clock's rising edge, -1 at the falling, 0 when its clock is something else or passes through logic}"""
        root = self.flat.ports[clock][1][0] if clock in self.flat.ports else None
        known = {root: 1} if root is not None else {}

        def sign(net, depth=0):
            if net in known or net not in self.driver or depth > 60:
                return known.get(net, 0)
            cell, pin, _ = self.driver[net]
            kind, pins = self.flat.cells[cell]
            ins = [p for p in pins if p != pin and pins[p]]
            f = self.does[kind].outs.get(pin, "") if kind in self.does and self.does[kind].kind == "logic" else ""
            got = 0
            if len(ins) == 1 and f:
                s = sign(pins[ins[0]][0], depth + 1)
                got = s * (1 if self.compiled(f)({ins[0]: 1}, 1) & 1 else -1)
            known[net] = got
            return got
        out = {}
        for n, c in self.names.states.items():
            if n not in self.flat.cells:
                continue
            kind, pins = self.flat.cells[n]
            m = re.fullmatch(r"\(?(!?)\(?(\w+)'?\)*", self.does[kind].clock.replace(" ", ""))
            s = sign(pins[m[2]][0]) if m and pins.get(m[2]) else 0
            out[n] = -s if m and m[1] else s
        self.clock_nets = {n for n, s in known.items() if s}
        return out

    def inputs_of(self, cell):
        kind, pins = self.flat.cells[cell]
        return {p: self.value.get(b[0]) for p, b in pins.items() if b and p not in self.does[kind].outs}

    def next_of(self, cell):
        """What a register takes at each edge, as (1 for certain, kept as it is), or None while its inputs aren't known."""
        d = self.does[self.flat.cells[cell][0]]
        v = self.inputs_of(cell)
        used = set(re.findall(r"[A-Za-z_]\w*", d.next + " " + d.clear + " " + d.preset)) - set(d.keeps)
        if d.kind != "register" or any(v.get(p) is None for p in used):
            return None
        f = self.compiled(d.next)
        zero, one = (f({**v, d.keeps[0]: q, d.keeps[1]: self.all ^ q}, self.all) & self.all for q in (0, self.all))
        if zero & ~one:
            return None                                                 # it turns over by itself: no cell of a real library does
        clear = self.compiled(d.clear)(v, self.all) & self.all if d.clear else 0
        preset = self.compiled(d.preset)(v, self.all) & self.all if d.preset else 0
        return zero & one, one & ~zero, clear, preset

    def spread(self):
        """Work out every wire that follows from the known ones."""
        waiting, todo = {}, []
        for n, (kind, pins) in self.flat.cells.items():
            d = self.does.get(kind)
            if n in self.memories:
                nets = [b for p, bits in pins.items() if p != "RD_DATA" for b in bits if isinstance(b, int) and b not in self.clock_nets]
            elif d and (d.kind == "logic" or d.kind == "register" and self.trusted.get(n) is None and self.clocks.get(n) == 1 or d.kind == "register" and n not in self.trusted):
                nets = [b for p, bits in pins.items() if p not in d.outs for b in bits if isinstance(b, int) and b not in self.clock_nets]
            else:
                continue
            waiting[n] = len({b for b in nets if b not in self.value})
            if not waiting[n]:
                todo.append(n)
        done = set()
        while todo:
            n = todo.pop()
            if n in done:
                continue
            done.add(n)
            before = [b for p in self.outs(n) for b in self.flat.cells[n][1].get(p, []) if isinstance(b, int) and b not in self.value]
            self.work_out(n)
            for b in before:
                if b in self.value:
                    for m in {x[0] for x in self.readers.get(b, ())}:
                        if m in waiting and m not in done:
                            waiting[m] = len({x for p, bits in self.flat.cells[m][1].items() if p not in self.outs(m) for x in bits if isinstance(x, int) and x not in self.value and x not in self.clock_nets})
                            if not waiting[m]:
                                todo.append(m)

    def outs(self, n):
        kind = self.flat.cells[n][0]
        return self.does[kind].outs if kind in self.does else self.box_outs(kind)

    def work_out(self, n):
        kind, pins = self.flat.cells[n]
        if n in self.memories:
            for net, v in zip(pins.get("RD_DATA", []), self.memories[n].run(self.value, self.n)):
                self.give(net, v, "worked out")
            return
        d = self.does[kind]
        if d.kind == "logic":
            v = self.inputs_of(n)
            if any(x is None for x in v.values()):                      # the clock is used as a value here
                return
            for pin, f in d.outs.items():
                if pins.get(pin):
                    self.give(pins[pin][0], self.compiled(f)(v, self.all) & self.all, "worked out")
            return
        got = self.next_of(n)
        if got:
            one, keep, clear, preset = got
            q = held(one & ~clear | preset, keep & ~clear & ~preset, self.n) << 1 & self.all
            self.put(n, q & ~clear | preset, "worked out")

    def check(self) -> set:
        """Hold each recorded register against what the gates say it must take. Returns those that don't fit."""
        bad = set()
        for n in self.bits:
            q = self.trusted.get(n)
            if q is None or self.clocks.get(n) != 1:
                continue
            got = self.next_of(n)
            if not got:
                continue
            one, keep, clear, preset = got
            must = ((one | keep & q) & ~clear | preset) << 1 & ~clear | preset
            off = ones((must ^ q) & self.all & ~1)                  # what was before the first cycle isn't known
            self.compared += self.n - 1
            self.differ += off
            if off > max(2, self.n // 200):
                bad.add(n)
                self.wrong.append(self.names.states[n].label)
        return bad

    def positive(self, n) -> bool:
        kind, pins = self.flat.cells[n]
        d = self.does[kind]
        return next((f == d.keeps[0] for p, f in d.outs.items() if pins.get(p)), True)

    def from_names(self, way):
        """A wire that still isn't known, such as what a memory gives out, may have a name in the source that the recording has."""
        lost = {b for b in self.driver if b not in self.value and b not in self.clock_nets}
        if not lost:
            return
        for name, nets in self.named(lost).items():
            v = self.recorded(name, way)
            if v is not None:
                for b in nets:
                    self.give(b, v, "recorded")
        self.spread()

    def named(self, lost) -> dict:
        out = defaultdict(list)
        top = self.names.details[self.names.top]
        mod = self.names.modules[self.names.top]["cells"]
        for name, c in mod.items():                                     # the top block's wires only: enough for what its own memories give out
            cell = self.names.spelled[self.names.top].get(name)
            for p, bits in c["connections"].items():
                for b, net in zip(bits, self.flat.cells.get(cell, ("", {}))[1].get(p, [])):
                    if net in lost and str(b) in top["nets"]:
                        out[top["nets"][str(b)]].append(net)
        return out

    def flips(self, net) -> int:
        """The cycles in which a wire has another value than in the one before."""
        v = self.value[net]
        return (v ^ v << 1) & self.all & ~1


class Memory:
    """A memory that Gates left whole: what is in it, from what is written, for what it gives out. It has nothing in it at first."""

    def __init__(self, named, cell):
        self.pins, self.label = cell[1], named.label
        self.reads = self.writes = None
        m = re.fullmatch(r"memory_.*_(\d+)x(\d+)", cell[0])
        self.words, self.width = (int(m[1]), int(m[2])) if m else (0, 0)

    def run(self, value, n) -> list:
        pins, w = self.pins, self.width
        rd, wr = len(pins["RD_DATA"]) // w, len(pins.get("WR_EN", [])) // w
        a = len(pins["RD_ADDR"]) // max(1, rd)
        get = lambda p, i, size: [value.get(b, 0) if b != "x" else 0 for b in pins[p][i * size:(i + 1) * size]]       # noqa: E731
        any_write = 0
        for b in pins.get("WR_EN", []):
            any_write |= value.get(b, 0) if b != "x" else 0
        inside, touched = {}, [0] * rd
        reading = [columns(get("RD_ADDR", i, a), n) for i in range(rd)]
        write = [(columns(get("WR_EN", i, w), n), columns(get("WR_ADDR", i, a), n), columns(get("WR_DATA", i, w), n)) for i in range(wr)] if any_write else []
        history = [bytearray(n // 8 + 1) for _ in range(rd * w)]
        for t in range(n):
            for i, at in enumerate(reading):
                word = inside.get(at[t], 0)
                touched[i] += t > 0 and at[t] != at[t - 1]
                k = i * w
                while word:
                    low = word & -word
                    history[k + low.bit_length() - 1][t >> 3] |= 1 << (t & 7)
                    word ^= low
            if any_write >> t & 1:
                for on, at, data in write:
                    if on[t]:
                        inside[at[t]] = inside.get(at[t], 0) & ~on[t] | data[t] & on[t]
        self.writes, self.reads = ones(any_write), sum(touched)
        return [int.from_bytes(h, "little") for h in history]


def columns(bits, n) -> list:
    """The value of a group of wires in each cycle, from each wire's own history."""
    out = [0] * n
    for k, v in enumerate(bits):
        text = bin(v)[:1:-1]
        at = text.find("1")
        while at >= 0:
            out[at] |= 1 << k
            at = text.find("1", at + 1)
    return out
