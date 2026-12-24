"""What a version of the design says, in words and tables: what to look at, and where; the area by block and by line; the slowest paths; its memories."""
from __future__ import annotations

import math
import re
from pathlib import Path

from chipsuite import Refused

from . import flow
from .version import KINDS, SMALL

KNOWN = re.compile(r"multiple conflicting drivers|is used but has no driver|Latch inferred|found logic loop|Replacing memory|Shell command|unmapped|tri-state")


def count(n, what) -> str:
    return f"{n:,} {what}{'' if n == 1 else 'es' if what.endswith(('ch', 's')) else 's'}"


def rounded(x, digits=None):
    if digits is None:
        digits = 0 if x >= 1000 else 1 if x >= 100 else 2
    x = round(x, digits)
    return int(x) if digits == 0 else x


def link(file, line, text=None):
    return {"text": text or f"{file}:{line}", "file": file, "line": line}


# --- what to look at

def every(v) -> list[dict]:
    out = []

    def add(level, where, code, text, more=None):
        out.append({"level": level, "file": where[0] if where else None, "line": where[1] if where else None, "code": code, "text": text, **({"more": more} if more else {})})

    def declared(mod, name):
        return next(iter(v.places(v.read.source.get(mod, {}).get("netnames", {}).get(name, {}).get("attributes", {}).get("src", ""))), None)
    for mod, m in v.read.source.items():
        for name, (at, bits, latch) in sorted(v.registers[mod].items()):
            if latch:
                add("warning", at, "LATCH", f"{name} becomes {count(len(bits), 'latch')}: in some cases it is given no value, so it must keep its last one.",
                    "If that isn't meant, give it a value in every case, for instance at the top of the block. A latch that is meant is written with always_latch.")
        for name, n in m["netnames"].items():
            if re.search("[01]", n.get("attributes", {}).get("init", "")) and not n.get("hide_name") and not name.startswith("__V"):
                add("warning", declared(mod, name), "INIT", f"{name} is given a value for when the chip is switched on. A chip's registers start with anything, so this is left out.", "Give it that value with a reset.")
    said = v.read.said + "\n" + v.said
    for mod, name, places in fought(v):
        also = ", ".join(f"{f}:{n}" for f, n in dict.fromkeys(places[1:]))
        add("error", places[0] if places else declared(mod, name), "MULTIDRIVEN", f"{name} is driven from more than one place{f': also from {also}' if also else ''}.",
            "On a chip those outputs would fight each other. Only one place may give a signal its value.")
    loose = {}
    for m in re.finditer(r"Warning: Wire (\S+?)\.\\(\S+)(?: \[(\d+)\])? is used but has no driver", v.read.said):
        loose.setdefault((m[1].lstrip("\\"), m[2]), set()).add(m[3])
    for (mod, name), bits in sorted(loose.items(), key=str):
        n = v.read.source.get(mod, {}).get("netnames", {}).get(name)
        if n and not n.get("hide_name"):
            nothing = "nothing gives it a value" if None in bits or len(bits) == len(n["bits"]) else f"nothing gives {len(bits)} of its {len(n['bits'])} bits a value"
            add("warning", declared(mod, name), "UNDRIVEN", f"{name} is used, but {nothing}.")
    if v.loops:
        places = sorted({(p.file, p.line) for i in v.loops for p in v.flat.gate(i).places}
                        or {p[:2] for m in re.finditer(r"found logic loop in module .*:\n((?:    .*\n)+)", said) for src in re.findall(r"^    cell .* source: (\S+)$", m[1], re.M) for p in v.places(src)})
        add("error", places[0] if places else None, "LOOP", f"The logic here depends on its own result: {count(len(v.loops), 'cell')} in a circle, or behind one, with no register between.",
            "Lines around it: " + ", ".join(f"{f}:{n}" for f, n in places[:12]) if places else None)
    for kind in sorted({g.type for _, g in v.unmapped}):
        got = [g for _, g in v.unmapped if g.type == kind]
        add("error", min(((p.file, p.line) for g in got for p in g.places), default=None), "NOCELL", f"{v.lib.process.name} has no cell for {kind}, which is needed {count(len(got), 'time')}.",
            "A tri-state, a register with both set and reset, or a block without its source is often the reason.")
    for m in v.read.memories:
        out.append(about_memory(v, m))
    gone = v.lost()
    for x in gone[:60]:
        part = "" if x["bits"] == x["of"] else f"{x['bits']} of the {x['of']} bits of "
        why = "nothing uses it" if x["why"] == "nothing uses it" else f"it is {x['why']}"
        add("info", x["place"], "GONE", f"No register is needed for {part}{x['name']}: {why}.")
    if len(gone) > 60:
        add("info", None, "GONE", f"And {len(gone) - 60} more registers that aren't needed.")
    quiet = v.quiet_lines()
    for at in quiet[:40]:
        add("info", at, "NOGATES", "No cell is counted for this line: its logic was constant, unused, the same as other logic, or went into the cells of other lines.")
    if len(quiet) > 40:
        add("info", None, "NOGATES", f"And {len(quiet) - 40} more lines that no cell is counted for.")
    for text in dict.fromkeys(m["text"] for m in flow.SAID.finditer(said) if m["level"] == "Warning" and not KNOWN.search(m["text"])):
        src = re.search(r"\$?([^\s$']+\.s?v):(\d+)", text)
        add("warning", next(iter(v.places(f"{src[1]}:{src[2]}.1-{src[2]}.9999")), None) if src else None, "YOSYS", text[:600])
    return sorted(out, key=lambda m: ("error", "warning", "info").index(m["level"]))


def fought(v):
    """(module, signal, the lines that drive it) for each signal that several outputs give a value. Drivers that can let go of a wire may share it."""
    for mod, m in v.read.source.items():
        by, names, seen = {}, v.signals(m), set()
        for name, p in m["ports"].items():
            if p["direction"] == "input":
                for b in p["bits"]:
                    by[b] = [None]
        for c in m["cells"].values():
            for p, bits in c["connections"].items():
                if c.get("port_directions", {}).get(p) == "output" and c["type"] != "$tribuf":
                    for b in bits:
                        by.setdefault(b, []).append(c)
        for b, cs in by.items():
            name = names.get(b, ("a signal without a name",))[0]
            if len(cs) > 1 and isinstance(b, int) and name not in seen:
                seen.add(name)
                yield mod, name, sorted({p[:2] for c in cs if c for p in v.places(c["attributes"].get("src", ""))[:1]})


def macro(job, m):
    """(area, where it comes from) that chip.json gives for a memory that stays whole: stages.gates.macros.NAME = {"area_um2": 41000, "from": "the maker's data sheet"}."""
    got = job.settings.get("macros", {})
    got = got.get(m["name"]) if isinstance(got, dict) else None
    if got is None:
        return None
    area = got.get("area_um2") if isinstance(got, dict) else None
    if not isinstance(area, (int, float)) or isinstance(area, bool) or not 0 < area < math.inf:
        raise Refused(f"chip.json: stages.gates.macros.{m['name']} should be an object with area_um2, a number, and from, where that comes from.")
    return area, str(got.get("from") or "chip.json, which doesn't say from where")


def about_memory(v, m) -> dict:
    """A memory in words: how it was counted, and whether a real one could take its place."""
    at = m["place"][0] if m["place"] else (None, None)
    size = f"{m['name']} holds {m['words']:,} words of {count(m['width'], 'bit')}"
    said = {"file": at[0], "line": at[1], "code": "MEMORY"}
    if not m["writes"]:
        return {**said, "level": "info", "code": "ROM", "text": f"{size} that nothing writes, so it is a table made of logic."}
    if m in v.built and m["bits"] <= SMALL:
        return {**said, "level": "info", "text": f"{size}. It is small enough to be built from {count(m['bits'], 'register')}."}
    reg, least = v.lib.smallest_register(), v.least(m)
    cost = f"{count(m['bits'], 'register')} of at least {reg.area:g} µm² each, over {rounded(least):,} µm² before the logic to reach them"
    rest = v.area - (v.tree["all"]["memories"] if m in v.built else 0)
    if rest > 0:
        cost += f". That is {least / rest:,.1f} times the area of all the rest"
    advice = []
    late = m["reads"] - m["clocked"]
    if late:
        advice.append(f"{late} of its {count(m['reads'], 'read')} must give the word in the same cycle as the address. A memory block (an SRAM) gives it after a clock edge, so read it into a register")
    if m["reads"] + m["writes"] > 1:
        advice.append(f"it is read in {count(m['reads'], 'place')} and written in {m['writes']}, all of which can happen in one cycle. The usual block does one thing a cycle, or one read and one write: split it into "
                      "banks that are each a memory of their own, or keep copies")
    advice += [x for x in [fake_ram(v, m)] if x]
    advice.append(f'when you know the block\'s size, put it in chip.json: "stages": {{"gates": {{"macros": {{"{m["name"]}": {{"area_um2": …, "from": "…"}}}}}}}}')
    text = f"{size}. As registers that would be {cost}. No chip is made like that, so it is left whole, and its area isn't in the numbers." if m in v.kept \
        else f"{size}, built from registers as asked: {cost}. A chip would use a memory block here."
    return {**said, "level": "warning", "text": text, "more": "To make it a real memory: " + "; ".join(advice) + "."}


def fake_ram(v, m) -> str:
    """asap7 comes with invented memory blocks. Those that fit best, and what they would take."""
    best = None
    for f in (v.lib.at / "lef").glob(v.lib.process.macros + "*_*x*.lef") if v.lib.process.macros else ():
        name, size = re.fullmatch(r"\w+?_(\d+)x(\d+)", f.stem), re.search(r"SIZE\s+([\d.]+)\s+BY\s+([\d.]+)", f.read_text(errors="replace"))
        if name and size:
            n = math.ceil(m["words"] / int(name[1])) * math.ceil(m["width"] / int(name[2]))
            got = (n * float(size[1]) * float(size[2]), n, f.stem)
            best = min(best or got, got)
    return f"the memory blocks that come with {v.lib.process.name} would take {best[1]} of {best[2]}, {rounded(best[0]):,} µm², each with one port. Their sizes are invented, for trying out layouts" if best else ""


# --- tables

def blocks(v, basis):
    rows, seen = [], {}

    def go(b, parent):
        key = (parent, b["module"])
        if key in seen:                                                 # the same block again in the same place: one row says how many
            seen[key][1] += 1
            return
        area, at = sum(b["all"][k] for k in KINDS), next(iter(v.of_gate(v.after[b["module"]].get("attributes", {}).get("src", ""))), None)
        name = "\u2003" * b["level"] + b["title"]
        seen[key] = [link(at.file, at.line, name) if at else name, 1, b["all"]["cells"], b["own"]["cells"], rounded(area), *(rounded(b["all"][k]) for k in KINDS), f"{100 * area / v.area:.1f}%" if v.area else ""]
        rows.append(seen[key])
        for x in sorted(b["inside"], key=lambda x: -sum(x["all"][k] for k in KINDS)):
            go(x, key)
    go(v.tree, None)
    return {"title": "By block", "columns": ["Block", "Copies", "Cells", "Cells of its own", "Area µm²", "Logic", "Registers", "Memories", "Share, each"], "rows": rows, "source": "estimated", "basis": basis}


def source_line(v, file, line) -> str:
    try:
        return Path(v.d.path, file).read_text(errors="replace").splitlines()[line - 1].strip()[:90]
    except (OSError, IndexError):
        return ""


def lines(v, own, basis):
    shared, rows, none = v.may_be(), [], {"cells": 0, "area": 0.0, "registers": 0}
    share = lambda x: f"{100 * x['area'] / v.area:.1f}%" if v.area else ""                 # noqa: E731
    for key in sorted({*own, *shared} - {None}, key=lambda k: (-own.get(k, none)["area"], -shared.get(k, 0), k)):
        x = own.get(key, none)
        rows.append([link(*key), source_line(v, *key), x["cells"], x["registers"], rounded(x["area"]), share(x), rounded(shared.get(key, 0.0))])
    if None in own:
        x = own[None]
        rows.append(["No single line", "made from several lines at once, or its line is lost", x["cells"], x["registers"], rounded(x["area"]), share(x), ""])
    return {"title": "By line", "columns": ["Line", "Source", "Cells", "Registers", "Area µm²", "Share", "And shared with other lines, up to"], "rows": rows, "source": "estimated", "basis": basis}


def slow(paths, basis):
    if not paths:
        return []
    p, about, rows = paths[0], f"ABC in {basis}; without wires", []
    for n, s in enumerate(p["steps"], 1):
        at = [link(*x) for x in s["lines"]]
        rows.append([n, s["cell"], s["block"] or "the top", at[0] if s["sure"] else "one of " + ", ".join(x["text"] for x in at) if at else "not known", s["drives"], s["adds"], s["at"]])
    ends = [[link(*x["to_line"][0], x["to"]) if x["to_line"] else x["to"], ", ".join(x["from"]), len(x["steps"]), x["ps"]] for x in paths]
    return [{"title": f"The slowest path: from {' or '.join(p['from'])} to {p['to']}", "columns": ["Step", "Cell", "Block", "Line", "Drives", "Adds ps", "At ps"], "rows": rows, "source": "estimated", "basis": about},
            {"title": "The slowest path to each register or output", "columns": ["Ends at", "Starts at", "Cells in a row", "ps"], "rows": ends, "source": "estimated", "basis": about}]


def memories(v):
    if not v.read.memories:
        return []
    rows = [[link(*m["place"][0][:2], m["name"]) if m["place"] else m["name"], v.title(m["module"]), m["words"], m["width"], m["bits"], m["reads"], m["clocked"], m["writes"],
             "a table of logic" if not m["writes"] else "left whole" if m in v.kept else "registers"] for m in v.read.memories]
    return [{"title": "Memories", "columns": ["Memory", "Block", "Words", "Bits each", "Bits", "Reads", "… after a clock edge", "Writes", "Here"], "rows": rows, "source": "counted"}]
