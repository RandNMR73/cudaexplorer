"""One version of a design as gates, with everything that is counted from them: by block, by line, the way in and out of every register, and what was lost on the way."""
from __future__ import annotations

import re
from collections import Counter, defaultdict
from pathlib import Path

from chipsuite import Refused, asks
from chipsuite.verilog import bare

from . import depth, flow, trace
from .trace import Place

KINDS = ("logic", "registers", "memories")
KIND = {"logic": "logic", "other": "logic", "register": "registers", "latch": "registers"}
SMALL = 2048                                                            # bits: a memory up to here is built from registers unless asked otherwise
MOST_BITS = 1 << 17
ZERO = re.compile(r"\s*(?:'?0|'0|\d+'s?[bhd]0+|\{[^{}]*\{?0\}?\})\s*[;,]")
STATE = re.compile(r"\$(a|ad|al|s)?(dff|dffe|dffsr|dffsre|dlatch|dlatchsr|sr|ff|dffce)")


def zeros(mod):
    """Whether a bit of a module as it was read can only ever be 0, as far as its registers and choices alone show: 0 goes in at every way in."""
    by = {}
    for c in mod["cells"].values():
        at, wide = c["connections"], len(c["connections"].get("Y", c["connections"].get("Q", [])))
        if c["type"] in ("$mux", "$pmux"):
            for k, b in enumerate(at["Y"]):
                by[b] = [at["A"][k], *at["B"][k::wide]]
        elif c["type"] in ("$dff", "$dffe"):
            for k, b in enumerate(at["Q"]):
                by[b] = [at["D"][k]]

    def zero(b):
        seen, todo = set(), [b]
        while todo:
            b = todo.pop()
            if b not in seen and b not in ("0", "x"):
                if b not in by:
                    return False
                seen.add(b)
                todo += by[b]
        return True
    return zero


class Version:
    def __init__(self, job, out, top, parameters, lib, options):
        self.job, self.d, self.out, self.top, self.parameters, self.lib = job, job.design, out, top, parameters, lib
        out.mkdir(exist_ok=True)
        job.say(f"Reading {top}…")
        self.read = got = flow.first(job, top, parameters, out, options["reader"], options["flat"])
        self.texts, self.found = {}, {}
        for m in got.memories:
            m["place"] = self.places(m["src"])[:1]
        self.built, self.kept = self.choose(got.memories, options["memories"])
        self.before, self.after, self.said = flow.second(job, got, lib, self.built, self.kept, out, options["aim"], self.d.period_ns)
        job.say("Following each cell back to its line…")
        self.registers = {m: self.states(x) for m, x in got.source.items()}
        self.nets = {m: trace.Net(x, lib, self.after) for m, x in self.after.items()}
        self.held, self.turned = {}, {}
        for m, net in self.nets.items():
            was = trace.Net(self.before[m], lib, self.before)
            self.held[m], self.turned[m] = self.holds(m, was)
            srcs = {n: c["attributes"].get("src", "") for n, c in self.before[m]["cells"].items()}
            trace.trace(was, net, lambda g, s=srcs: self.of_gate(s.get(g.name, "")), lambda n, i, bit=False, m=m: self.owner(m, n, i, bit))
            for i, g in enumerate(net.gates):
                if g.places and all(p.memory for p in g.places) and g.kind in ("logic", "register", "latch"):
                    g.kind = "memory"
                if g.kind in ("register", "latch", "memory", "macro") and not g.does:
                    g.label = self.label(m, net, i)
        self.copies = Counter()
        self.tree = self.walk(top, top, 0)
        self.unmapped = [(m, g) for m, net in self.nets.items() for g in net.gates if g.kind == "unknown"]
        self.time()

    # --- where things are in the source

    def display(self, file) -> str:
        return flow.shown(file, self.d)

    def places(self, src) -> list[tuple]:
        """The innermost pieces of the design's own text that a src attribute names: (file, line, column, last line, last column)."""
        got = []
        for at in trace.ranges(src):
            if self.read.plain and at[0].endswith("/plain.v"):
                at = self.read.plain.origin(*at[1:])
            if at and "/share/yosys/" not in at[0] and at[1]:
                got.append((self.display(at[0]), *at[1:]))
        return trace.smallest(got)

    def of_gate(self, src):
        if src not in self.found:
            m = re.search(r"@memory(\d+)", src)
            if m:
                self.found[src] = self.of_memory(self.built[int(m[1]) - 1])
            else:
                self.found[src] = frozenset(Place(p[0], p[1]) for p in self.places(src))
        return self.found[src]

    @staticmethod
    def of_memory(m):
        return frozenset(Place(p[0], p[1], m["name"]) for p in m["place"])

    def lines(self, file) -> list[str]:
        """A file's lines with comments and strings blanked."""
        if file not in self.texts:
            try:
                self.texts[file] = bare(Path(self.d.path, file).read_text(errors="replace")).splitlines()
            except OSError:
                self.texts[file] = []
        return self.texts[file]

    def states(self, mod) -> dict:
        """The registers as they were written: {signal: (its place, its bits, whether it is a latch)}."""
        names, out = self.signals(mod), {}
        for c in mod["cells"].values():
            if not STATE.fullmatch(c["type"]):
                continue
            where = self.places(c["attributes"].get("src", ""))
            for b in c["connections"].get("Q", []):
                if b in names:
                    name = names[b][0]
                    if name not in out:
                        out[name] = [self.set_at(name, where[0]) if where else None, set(), "latch" in c["type"] or c["type"] == "$sr"]
                    out[name][1].add(names[b][1])
        return out

    @staticmethod
    def signals(mod) -> dict:
        """{bit: (name, its place in it)} by the names the source gave."""
        out = {}
        for name, n in sorted(mod["netnames"].items(), key=lambda x: (x[0].count("."), len(x[0]))):
            if not n.get("hide_name") and not name.startswith("__V"):    # Verilator's own go by those
                for k, b in enumerate(n["bits"]):
                    if isinstance(b, int):
                        out.setdefault(b, (name, k))
        return out

    def set_at(self, name, at) -> Place:
        """The line that gives a register its next value: Yosys only says which always block it is in. The first that isn't a reset to 0; the block if none is found."""
        file, first, _, last, _ = at
        text, short, zero = self.lines(file), re.escape(name.split(".")[-1].split("$")[0]), None
        for n in range(first, min(last, len(text)) + 1):
            line = text[n - 1]
            for m in re.finditer(r"<=|(?<![=!<>])=(?!=)", line):
                left = line[:m.start()]
                while "(" in left and left.count("(") > left.count(")"):        # inside a condition: a comparison
                    left = ""
                left = re.sub(r"\[[^\[\]]*\]", " ", re.sub(r"\([^()]*\)", " ", re.split(r";|\bbegin\b|\belse\b", left)[-1]))
                if re.search(rf"(?<![\w$.]){short}(?![\w$])", left):
                    if not ZERO.match(line[m.end():]):
                        return Place(file, n)
                    zero = zero or Place(file, n)
        return zero or Place(file, first)

    def owner(self, mod, net, i, bit=False):
        """The place of something that isn't logic: a register's line, a memory's, a block's, or an input's declaration."""
        if bit:
            name = net.inputs.get(i, ("",))[0]
            return self.of_gate(net.mod["netnames"].get(name, {}).get("attributes", {}).get("src", ""))
        g = net.gates[i]
        key = (mod, net.mod is self.after.get(mod), i)
        if key in self.found:
            return self.found[key]
        got = frozenset()
        if g.kind == "macro":
            got = next((self.of_memory(m) for m in self.read.memories if m["module"] == mod and m["cell"] == g.name), got)
        elif g.kind in ("register", "latch"):
            for b in (x for p in g.outs for x in g.pins.get(p, [])):
                name = self.held[mod].get(g.name, self.names(net).get(b, ("",)))[0]
                m = re.fullmatch(r"(.*)\[(\d+)\]", name)
                memory = m and next((x for x in self.built if x["module"] == mod and x["name"] == m[1]), None)
                if memory:
                    got = self.of_memory(memory)
                else:
                    home, signal = self.home(mod, name)
                    state = self.registers.get(home, {}).get(signal)
                    got = frozenset([state[0]]) if state and state[0] else self.of_gate(net.mod["netnames"].get(name, {}).get("attributes", {}).get("src", ""))
                if got:
                    break
        else:
            got = self.of_gate(net.mod["cells"][g.name]["attributes"].get("src", ""))
        self.found[key] = got
        return got

    def holds(self, mod, was) -> tuple[dict, set]:
        """{register cell: the bit of the source it keeps, as (signal, its place in it)}, and those cells that give the opposite of it. From just before ABC, when a cell that only gives the opposite of its bit
        (all of asap7's do) still has its inverter behind it. ABC may take that into other logic, but it leaves the registers and their cells' names as they are."""
        names, out, turned = self.names(was), {}, set()
        built = {m["name"] for m in self.built if m["module"] == mod}

        def kept(name):
            home, signal = self.home(mod, name)
            return signal in self.registers.get(home, {}) or re.sub(r"\[\d+\]$", "", name) in built
        for g in was.gates:
            if g.kind not in ("register", "latch"):
                continue
            bits = [b for p in g.outs for b in g.pins.get(p, [])]
            for turns in range(3):
                found = next((names[b] for b in bits if b in names and kept(names[b][0])), None)
                if found:
                    out[g.name] = found
                    if turns % 2:
                        turned.add(g.name)
                    break
                bits = [b for x in bits for j, _, _ in was.readers.get(x, []) if was.gates[j].type == "$_NOT_" for b in was.gates[j].pins["Y"]]
        return out, turned

    def names(self, net) -> dict:
        """The signal and place of each bit. A register's own name goes first: other names are often only another way to say it."""
        key = id(net.mod)
        if key not in self.found:
            out = self.signals(net.mod)
            m = next((n for n, x in [*self.after.items(), *self.before.items()] if x is net.mod), "")
            for name, n in net.mod["netnames"].items():
                home, signal = self.home(m, name)
                if signal in self.registers.get(home, {}):
                    for k, b in enumerate(n["bits"]):
                        if isinstance(b, int) and (out.get(b, ("",))[0] not in self.registers.get(m, {}) or out[b][0] == name):
                            out[b] = (name, k)
            self.found[key] = out
        return self.found[key]

    def home(self, mod, name) -> tuple:
        """After flattening, a name is the path of blocks to it: which module it was written in, and its name there."""
        parts = name.split(".")
        while len(parts) > 1:
            here = self.read.source.get(mod, {}).get("cells", {})
            k = next((k for k in range(1, len(parts)) if here.get(".".join(parts[:k]), {}).get("type") in self.read.source), 0)
            if not k:
                break
            mod, parts = here[".".join(parts[:k])]["type"], parts[k:]
        return mod, ".".join(parts)

    def spell(self, mod, name, k) -> str:
        """count[3], or sum[1][0][5] for an array that Verilator's reading made one long signal of."""
        home, signal = self.home(mod, name)
        a = self.read.plain and self.read.plain.arrays.get((home, signal))
        width = 1
        for x in (self.after, self.before, self.read.source):
            if name in x.get(mod, {}).get("netnames", {}):
                width = len(x[mod]["netnames"][name]["bits"])
                break
        if not a:
            return f"{name}[{k}]" if width > 1 else name
        k, rest, index = k // a["width"], k % a["width"], []
        for d, low in zip(reversed(a["dims"]), reversed(a["lows"])):
            index.append(k % d + low)
            k //= d
        return name + "".join(f"[{i}]" for i in reversed(index)) + (f"[{rest}]" if a["width"] > 1 else "")

    def label(self, mod, net, i) -> str:
        g = net.gates[i]
        if g.kind == "macro":
            return next((m["name"] for m in self.read.memories if m["module"] == mod and m["cell"] == g.name), g.name)
        if g.name in self.held[mod]:
            return self.spell(mod, *self.held[mod][g.name])
        for b in (x for p in g.outs for x in g.pins.get(p, [])):
            if b in self.names(net):
                return self.spell(mod, *self.names(net)[b])
        return g.name

    # --- memories

    def choose(self, found, how) -> tuple[list, list]:
        built = [m for m in found if how == "registers" or how == "auto" and m["bits"] <= SMALL or not m["writes"]]
        bits = sum(m["bits"] for m in built if m["writes"])
        if bits > MOST_BITS:
            m = max(built, key=lambda m: m["bits"])
            least = bits * self.lib.smallest_register().area
            raise Refused(f"Its memories have {bits:,} bits, most of them in {m['name']}. Built from registers they would need at least {least:,.0f} µm², and hours of work here. Leave them whole.", asks("memories", "auto"))
        return built, [m for m in found if m not in built]

    def least(self, m) -> float:
        """The area of a memory's bits as the smallest registers there are, without the logic to read and write them."""
        return m["bits"] * self.lib.smallest_register().area

    # --- the blocks

    def title(self, mod) -> str:
        """A module's name as written, with its parameters where it has any."""
        m = self.after.get(mod) or self.read.source.get(mod, {})
        plain = self.read.plain
        name = plain.titles.get(mod, mod) if plain else m.get("attributes", {}).get("hdlname", mod).lstrip("\\")
        if plain:
            given = plain.params.get(mod, {})
        else:
            given = {k: int(v, 2) if re.fullmatch("[01]{32}", v) else v for k, v in m.get("parameter_default_values", {}).items()}
        return name + (f" ({', '.join(f'{k}={v}' for k, v in given.items())})" if given and mod != self.top else "")

    def walk(self, mod, path, level) -> dict:
        """The blocks inside one another, each with what is in it alone (own) and with those inside it (all)."""
        self.copies[mod] += 1
        if sum(self.copies.values()) > 50_000:
            raise Refused("The design has over 50,000 blocks. Look at a part of it.", asks("top"))
        own = {"cells": 0, **{k: 0.0 for k in KINDS}}
        inside = []
        for g in self.nets[mod].gates:
            if g.kind == "block":
                inside.append(self.walk(g.type, f"{path}.{g.name}", level + 1))
            elif g.kind not in ("macro", "unknown"):
                own["cells"] += 1
                own["memories" if g.kind == "memory" else KIND[g.kind]] += g.area
        every = {k: own[k] + sum(x["all"][k] for x in inside) for k in own}
        return {"module": mod, "title": self.title(mod), "path": path, "level": level, "own": own, "all": every, "inside": inside}

    def each(self):
        """Every kind of gate with how many times its block is in the design."""
        for m, net in self.nets.items():
            if self.copies[m]:
                for g in net.gates:
                    yield m, g, self.copies[m]

    def by_line(self) -> dict:
        """{(file, line): what came from it alone}, and under None what came from several or can't be told."""
        out = defaultdict(lambda: {"cells": 0, "area": 0.0, "registers": 0, "memory": None})
        for _, g, n in self.each():
            if g.kind in ("block", "macro", "unknown"):
                continue
            p = next(iter(g.places)) if len(g.places) == 1 else None
            row = out[(p.file, p.line) if p else None]
            row["cells"] += n
            row["area"] += n * g.area
            row["registers"] += n * (not g.does)
            row["memory"] = p.memory if p else None
        return dict(out)

    def may_be(self) -> dict:
        """{(file, line): the area that came from this line and others together}. One cell counts at each of its lines here, so these don't add up."""
        out = defaultdict(float)
        for _, g, n in self.each():
            if len(g.places) > 1 and g.kind not in ("block", "macro", "unknown"):
                for p in {(p.file, p.line) for p in g.places}:
                    out[p] += n * g.area
        return dict(out)

    @property
    def area(self):
        return sum(self.tree["all"][k] for k in KINDS)

    # --- time

    def time(self):
        self.flat = self.when = None
        self.no_time, self.loops, self.levels = "", [], 0
        if self.unmapped:
            self.no_time = "some of it has no cell"
            return
        try:
            self.flat = depth.Flat(self.nets, self.top)
        except Refused as err:
            self.no_time = str(err)
            return
        self.job.say("Asking ABC for the slowest path…")
        self.when, self.loops = depth.run(self.job, self.flat, self.lib, self.out)
        if self.when is None:
            self.no_time = "its logic runs in a circle"
            return
        row = {}
        for i in self.flat.sorted()[0]:
            g = self.flat.gate(i)
            came = [self.flat.driver[b] for p, bits in self.flat.gates[i][3].items() if p not in g.outs for b in bits if b in self.flat.driver]
            row[i] = 1 + max((row.get(j, 0) for j in came), default=0)
        self.levels = max(row.values(), default=0)

    @property
    def slowest(self):
        return max(self.when.values(), default=0.0) if self.when is not None else None

    def end_name(self, i, pin, k) -> str:
        """Where a path begins or ends, as the source names it."""
        if i is None:
            width = len(self.flat.ports[pin])
            return f"{'input' if self.after[self.top]['ports'][pin]['direction'] == 'input' else 'output'} {pin}" + (f"[{k}]" if width > 1 else "")
        mod, path, j, _ = self.flat.gates[i]
        g = self.nets[mod].gates[j]
        return f"{path}{g.label or g.name}" + (f", its {pin.replace('_', ' ').lower()}" if g.kind == "macro" else "")

    def step(self, i, was) -> dict:
        mod, path, j, _ = self.flat.gates[i]
        g = self.nets[mod].gates[j]
        return {"cell": g.type, "block": path.rstrip("."), "module": mod, "gate": j, "at": round(self.when[i], 1), "adds": round(self.when[i] - was, 1), "area": g.area,
                "lines": sorted((p.file, p.line) for p in g.places)[:6], "sure": len(g.places) == 1, "drives": len({x for b in self.flat.gates[i][3][g.outs[0]] for x in self.flat.readers.get(b, [])})}

    def paths(self, most=12) -> list[dict]:
        """The slowest path to each group of registers or ports, slowest first: from its end back along the latest input of each cell."""
        if self.when is None:
            return []
        out, seen = [], set()
        for t, last, i, pin, k in depth.ends_of(self.flat, self.when):
            name = self.end_name(i, pin, k)
            group = re.sub(r"\[\d+\]", "", name)
            if group in seen:
                continue
            seen.add(group)
            gates = depth.back(self.flat, self.when, last)
            starts = list(dict.fromkeys(self.end_name(*s) for s in depth.start_of(self.flat, gates[0], self.when)))
            steps, was = [], 0.0
            for g in gates:
                steps.append(self.step(g, was))
                was = self.when[g]
            owner = self.flat.gates[i] if i is not None else None
            place = sorted((p.file, p.line) for p in self.nets[owner[0]].gates[owner[2]].places)[:1] if owner else []
            out.append({"from": starts[:3], "to": name, "to_line": place, "ps": round(t, 1), "steps": steps})
            if len(out) == most:
                break
        return out

    # --- what went missing

    def lost(self) -> list[dict]:
        """Registers in the source that aren't in the gates, or only in part, and why if that can be seen."""
        return [x for m in self.after if self.copies[m] for x in self.lost_in(m)]

    def lost_in(self, mod) -> list[dict]:
        out, net = [], self.nets[mod]
        kept = {m["name"] for m in self.read.memories if m["module"] == mod}
        still = {self.held[mod][g.name] for g in net.gates if g.name in self.held[mod]}
        zero = zeros(self.read.source[mod]) if mod in self.read.source else None
        for name, (place, bits, _) in sorted(self.registers.get(mod, {}).items()):
            base = re.sub(r"\[\d+\]$", "", name)
            if base in kept or name in kept or "$" in name:             # a $: one that Yosys made up, for a function's own variables
                continue
            first = self.read.source[mod]["netnames"][name]["bits"] if zero else []
            there = net.mod["netnames"].get(name, {}).get("bits", [])
            why = defaultdict(list)
            for k in sorted(bits):
                if (name, k) in still:
                    continue
                b = there[k] if k < len(there) else None
                if first and zero(first[k]):
                    why["always 0"].append(k)
                elif there and k >= len(there):                         # Yosys made it narrower, and doesn't say why
                    why["a copy of the bit below, or not used"].append(k)
                elif b in ("0", "1"):
                    why[f"always {b}"].append(k)
                elif b == "x" or b is None or b not in net.driver:
                    why["nothing uses it"].append(k)
                else:
                    g = net.gates[net.driver[b][0]]
                    if g.does and g.type in {t for t, _ in self.lib.process.ties}:
                        why[f"always {self.tied(g, net.driver[b][1])}"].append(k)
                    elif self.names(net).get(b, (name,))[0] != name and not g.does:
                        why[f"the same as {self.names(net)[b][0]}"].append(k)
            for reason, ks in why.items():
                out.append({"module": mod, "name": name, "bits": len(ks), "of": len(bits), "place": place, "why": reason})
        return out

    def tied(self, g, pin):
        (hi, hp), _ = self.lib.process.ties
        return 1 if (g.type, pin) == (hi, hp) else 0

    def quiet_lines(self) -> list[tuple]:
        """Lines with logic in the source that left no gate behind. A line that only chooses, such as an if, doesn't count: its choice is made in the lines below it."""
        had, has = set(), set()
        for m, mod in self.read.source.items():
            if m in self.nets or self.top in self.nets:
                for c in mod["cells"].values():
                    if c["type"].startswith("$") and not STATE.fullmatch(c["type"]) and not c["type"].startswith(("$mem", "$mux", "$pmux", "$scopeinfo")):
                        had |= {(p.file, p.line) for p in self.of_gate(c["attributes"].get("src", ""))}
        for m, net in self.nets.items():
            has |= {(p.file, p.line) for g in net.gates for p in g.places}
        for mod in self.before.values():
            for c in mod["cells"].values():
                has |= {(p.file, p.line) for p in self.of_gate(c["attributes"].get("src", ""))}
        for m in self.read.memories:
            has |= {(p[0], p[1]) for p in m["place"]}
        return sorted(had - has)

    # --- to compare with, later

    def summary(self) -> dict:
        blocks = defaultdict(lambda: {"copies": 0, "cells": 0, "area": 0.0})

        def go(b):
            x = blocks[b["title"].split(" (")[0]]
            x["copies"] += 1
            x["cells"] += b["own"]["cells"]
            x["area"] += sum(b["own"][k] for k in KINDS)
            for y in b["inside"]:
                go(y)
        go(self.tree)
        lines = {f"{k[0]}:{k[1]}" if k else "": [v["cells"], round(v["area"], 4)] for k, v in self.by_line().items()}
        files = sorted({k.rpartition(":")[0] for k in lines if k and not k.startswith("/")})
        texts = {f: Path(self.d.path, f).read_text(errors="replace") for f in files}
        return {"top": self.top, "parameters": self.parameters, "process": self.lib.process.name, "cells": self.tree["all"]["cells"], "area": round(self.area, 4),
                **{k: round(self.tree["all"][k], 4) for k in KINDS}, "bits": self.bits(), "levels": self.levels if self.when is not None else None, "ps": self.slowest,
                "whole": sum(m["bits"] * self.copies[m["module"]] for m in self.kept), "blocks": dict(blocks), "lines": lines, "texts": texts}

    def bits(self) -> int:
        return sum(n for _, g, n in self.each() if g.kind in ("register", "latch", "memory") and not g.does)
