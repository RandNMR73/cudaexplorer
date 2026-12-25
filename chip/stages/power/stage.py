"""Power: what a simulated run costs in this process, and which lines, blocks and cycles it goes to. docs/CHIP_POWER.md says how it works and how far each number can be trusted."""
from __future__ import annotations

import importlib
import json
import re
from collections import defaultdict

from chipsuite import Refused, asks, stages
from chipsuite.stages import program

from . import activity, energy

TITLE = "Power"
ORDER = 90
TOOL = "OpenSTA, which comes with OpenROAD"
RUNS_CODE = True                                                        # a design with a program is run again with every register recorded; a testbench is not: its recording is used
SHOWS = ("The power and energy of a simulated run, by line, block, kind and moment, from how often each wire really changed. "
         "It runs straight after Gates and Simulate, with the wires guessed. Once Layout has run it uses the real ones, and each answer says which.")
PROVES = "With these inputs, these cells and these wires use this much by the process's own tables, in one corner."
PROVES_NOT = ("Nothing was measured on a chip. Wires that change more than once in a cycle (glitches) are counted once, so real power is higher. Other inputs give other numbers.")


def part(stage, name):
    """A file of another stage. Not while this file loads: the stages load each other in no fixed order."""
    s = stages.find(stage)
    if s.fault:
        raise Refused(s.fault)
    return importlib.import_module(f"chip_stage_{stage}.{name}")


OPTIONS = {
    "period_ns": {"label": "Clock period, ns", "default": 0.0, "about": "how long a clock cycle lasts. 0: as in the layout, or as chip.json says, or the shortest the design can have"},
    "wires": {"label": "Wires", "default": "auto", "values": ["auto", "guessed", "routed"],
              "about": "auto: the wires of the Layout stage if it has run on these gates, a guess otherwise. guessed: before any layout. routed: with the layout, which is made now if there is none"},
    "first": {"label": "First cycle", "default": 0, "about": "the first cycle of the run to count"},
    "last": {"label": "Last cycle", "default": 0, "about": "the cycle to stop before. 0: the end of the run"},
    "assume": {"label": "Assume changes", "default": 0.0, "about": "instead of a simulated run: how often each input changes in a cycle, such as 0.1. OpenSTA then guesses the rest, and the result says so"},
}
WINDOWS, MOST_WORK = 60, 1_500_000                                      # moments of the run looked at one by one, and cells times moments
KINDS = {"clock": "Clock", "register": "Registers", "logic": "Logic", "memory": "Memories built from registers", "leakage": "Leakage"}


def tools():
    return [program("openroad", "https://github.com/The-OpenROAD-Project/OpenROAD", ("-version",))]


def run(job):
    d, o = job.design, job.options
    d.check()
    if not 0 <= o["assume"] <= 2:
        raise Refused("The changes assumed should be 0 to 2 a cycle.", asks("assume"))
    netlist = part("timing", "netlist")
    s = part("timing", "sta").Setup(job)
    if not s.clock:
        raise Refused(f"Power needs a clock to count cycles with, and {s.no_clock}. Name it in chip.json: \"clock\": \"clk\".")
    period, said = s.asked, "chip.json's"
    if job.options["period_ns"]:
        said = "the one asked for"
    elif s.record:
        said = "the layout's"
    if not period:
        period, said = fastest(s), "the fastest this design can run at, since nobody said one"
    flat = netlist.from_verilog((s.layout / "route.v").read_text(), s.top) if s.layout else netlist.from_gates(s.names.modules, s.top, s.names.spelled)
    does = netlist.behaviour(s.process.library.files, {t for t, _ in flat.cells.values()})
    wires, what = None, ""
    if not o["assume"]:
        job.say("Following the simulated run through the gates…")
        rec, way, what = (activity.of_program if d.program else activity.of_bench)(job, s.names)
        if other_size(s.gates["data"].get("given"), s.names.modules[s.top]["ports"], rec.bits, way):
            raise Refused(f"Gates made {s.top} with {', '.join(f'{k}={v}' for k, v in s.gates['data']['given'].items())}, which isn't the size that was simulated, so the run can't say how often these gates "
                          "switch. Assume how often the inputs change instead, or have Gates make the design's own size.", asks("assume", 0.1, "a common guess, and not a measurement"))
        wires = activity.Wires(flat, s.names, does, part("gates", "cells").compiled, rec, way, s.clock)
        if wires.bits and not any(v is not None for v in wires.trusted.values()):
            raise Refused("None of the design's registers could be found in the simulated run, so no switching could be matched.")
        if wires.compared and wires.differ > wires.compared / 20:
            raise Refused(f"The simulated run doesn't fit these gates: {100 * wires.differ / wires.compared:.0f}% of the values the gates give their registers aren't those of the run. "
                          "The testbench may give the design other parameters than chip.json.")
    first, last = window(o, wires)
    job.say("Asking OpenSTA what each change costs…")
    found = energy.ask(job, s, period, flat, wires, first, last, o["assume"], WINDOWS, MOST_WORK)
    return told(job, s, period, said, flat, wires, what, first, last, found)


def other_size(given, ports, bits, way) -> bool:
    """Whether a block that Gates was asked to make with parameters of its own (`given`) has inputs of another width than in the simulated run."""
    return bool(given) and any(bits.get(way + n, len(p["bits"])) != len(p["bits"]) for n, p in ports.items() if p["direction"] == "input")


def fastest(s) -> float:
    ns = part("timing", "paths").fastest(s)
    if not ns:
        raise Refused("Watts need a clock's period, nobody said one, and no path in the design limits it.", asks("period_ns", always="period_ns"))
    return round(ns, 4)


def window(o, wires) -> tuple:
    if not wires:
        return 0, 0
    first, last = o["first"], o["last"] or wires.n
    if not 0 <= first < last <= wires.n or last - first < 2:
        raise Refused(f"The run has cycles 0 to {wires.n}: give a first and a last at least two apart.", asks("last"))
    return first, last


def scaled(value, unit) -> tuple:
    for by, p in ((1, ""), (1e-3, "m"), (1e-6, "µ"), (1e-9, "n"), (1e-12, "p"), (1e-15, "f")):
        if abs(value) >= by:
            return float(f"{value / by:.4g}"), p + unit
    return (0.0, unit) if not value else (float(f"{value / 1e-15:.3g}"), "f" + unit)


def words(value, unit) -> str:
    v, u = scaled(value, unit)
    return f"{v:.3g} {u}"


def told(job, s, period, said, flat, wires, what, first, last, f):
    basis, names, d = s.basis, s.names, job.design
    seconds = (last - first) * period * 1e-9 if wires else None
    if wires:
        basis += f"; switching from {what}, without glitches"
    else:
        basis += f"; switching assumed: each input changes {job.options['assume']:g} times a cycle, and OpenSTA guesses the rest"
    est = lambda name, value, unit: {"name": name, "value": value, "unit": unit, "source": "estimated", "basis": basis}                 # noqa: E731
    messages, tables = [], []
    total = f["total"]
    cells = f["cells"]                                                  # {name: (clock, switching of the rest, leakage)} in watts
    kinds = {k: 0.0 for k in KINDS}
    lines, blocks, untold = defaultdict(lambda: [0.0, 0.0, 0.0, 0]), defaultdict(float), 0.0
    for n, (clock, rest, leak) in cells.items():
        c = names.cells.get(n)
        kind = c.kind if c else "logic"
        kinds["clock"] += clock
        kinds["leakage"] += leak
        kinds[{"added": "logic", "clock": "clock", "macro": "memory"}.get(kind, kind)] += rest
        row = lines[c.at if c and c.at else why(c)]
        row[0] += clock + rest + leak
        row[1] += clock
        row[2] += leak
        row[3] += 1
        blocks[c.block if c else ""] += clock + rest + leak
    untold = sum(v[0] for k, v in lines.items() if isinstance(k, str))
    share = lambda w: f"{w / total:.1%}" if total else ""               # noqa: E731
    per = f" at {period:g} ns"
    numbers = [est("Average power" + (", switching assumed" if not wires else ""), *scaled(total, "W"))]
    if wires:
        joules = total * seconds
        numbers += [est("Energy of the run", *scaled(joules, "J")), est("Energy each cycle", *scaled(joules / (last - first), "J"))]
        if f["windows"]:
            peak = max(f["windows"], key=lambda w: w["watts"])
            numbers.append(est("Most power, in one part of the run", *scaled(peak["watts"], "W")))
        numbers.append({"name": "Cycles counted", "value": last - first, "source": "simulated"})
    numbers += [est(f"… {name}", *scaled(kinds[k], "W")) for k, name in KINDS.items() if kinds[k]]
    top = sorted(((k, v) for k, v in lines.items() if isinstance(k, tuple)), key=lambda x: -x[1][0])
    quiet = idle_clocks(s, wires, flat, cells, first, last) if wires else {}
    each = (lambda w: round(w * seconds / (last - first) * 1e12, 5)) if wires else (lambda w: None)
    rows = []
    for k, v in sorted(lines.items(), key=lambda x: -x[1][0])[:60]:
        at = {"text": f"{k[0]}:{k[1]}", "file": k[0], "line": k[1]} if isinstance(k, tuple) else k
        rows.append([at, source(d, k) if isinstance(k, tuple) else "", v[3], *([each(v[0])] if wires else []), float(f"{v[0] * 1e6:.4g}"), share(v[0]), share(v[1])])
    tables.append({"title": "By line", "columns": ["Line", "Source", "Cells", *(["pJ a cycle"] if wires else []), "µW", "Of all", "… its registers' clock"], "rows": rows, "source": "estimated", "basis": basis})
    if len(names.titles) > 1:
        tables.append({"title": "By block", "columns": ["Block", "Module", "µW, itself", "µW, with those inside", "Of all"], "source": "estimated", "basis": basis,
                       "rows": [[b or s.top, names.titles[b], float(f"{blocks.get(b, 0) * 1e6:.4g}"), float(f"{w * 1e6:.4g}"), share(w)] for b, w in within(names.titles, blocks)[:40]]})
    if quiet:
        gate = [(k, v) for k, v in sorted(quiet.items(), key=lambda x: -x[1]["watts"]) if v["watts"] > 0.01 * total]
        if gate:
            tables.append({"title": "Registers clocked while they keep their value: what a gated clock could save at most", "columns": ["Line", "Register", "Bits", "Cycles unchanged", "µW", "Of all"], "source": "estimated", "basis": basis,
                           "rows": [[{"text": f"{k[0]}:{k[1]}", "file": k[0], "line": k[1]}, v["name"], v["bits"], f"{v['still']:.0%}", float(f"{v['watts'] * 1e6:.4g}"), share(v["watts"])] for k, v in gate[:15]]})
    caveats = [s.wires_said]
    if wires:
        got = coverage(s, wires, f)
        caveats.insert(0, got["said"])
        if wires.wrong:
            messages.append({"level": "warning", "code": "NOTMATCHED", "text": f"{', '.join(wires.wrong[:6])}{' …' if len(wires.wrong) > 6 else ''}: the run's values aren't those the gates give {'it' if len(wires.wrong) == 1 else 'them'}, "
                             "so the gates' were used."})
        caveats.append("The simulation has one value for each wire in each cycle. In a chip, logic whose inputs arrive at different times changes more often than that (glitches), above all in deep arithmetic. That part is missing, so the logic's power is too low.")
    else:
        got = None
        caveats.insert(0, f"Switching is assumed, not simulated: every input changes {job.options['assume']:g} times a cycle, and OpenSTA spreads that through the gates by probabilities. The real run can use several times more or less.")
    caveats.append(f"The clock's period is {period:g} ns, {said}. Changing it changes the watts, but hardly the energy of the run.")
    pins = clock_load(s, flat, period)
    if not s.layout:
        caveats.append(f"The clock's tree isn't built yet, so it is not in these numbers. Its wires and buffers often use as much as the registers do. The registers' clock pins alone need {words(pins, 'W')} from it. Run Layout to have it counted.")
    macros = memories(job, s, wires, first, last, period)
    if macros:
        caveats.append(macros["said"])
        tables.append(macros["table"])
        if macros["watts"]:
            numbers.append({"name": "Memories left whole, not in the average", "value": scaled(macros["watts"], "W")[0], "unit": scaled(macros["watts"], "W")[1], "source": "estimated", "basis": macros["basis"]})
    gated = [names.states[n].label for n, c in wires.clocks.items() if not c] if wires else []
    if gated:
        caveats.append(f"{len(gated):,} register bits have a clock that goes through logic, such as {gated[0]}. It is counted as if it always ran.")
    caveats.append(f"One corner only: {s.process.kit.corner}. A hot chip leaks far more, and power grows with the square of the voltage.")
    if not s.process.kit.real:
        caveats.append(f"{s.process.kit.name} is a process for teaching: no factory makes it. Use it to compare versions.")
    head = f"{words(total, 'W')} on average{per}"
    if wires:
        head += f": {words(total * seconds, 'J')} for the run's {last - first:,} cycles, {words(total * seconds / (last - first), 'J')} each"
    else:
        head = f"{words(total, 'W')}{per} if each input changes {job.options['assume']:g} times a cycle. That is assumed, not simulated"
    if top:
        k, v = top[0]
        head += f". {k[0]}:{k[1]} uses the most, {v[0] / total:.0%}"
    head += f"; {s.wires_short}."
    if macros:
        head += f" Not counted: {'the memory' if len(s.names.macros) == 1 else 'the memories'} {', '.join(dict.fromkeys(c.label.split('.')[-1] for c in s.names.macros))}" + (", whose energy isn't known." if macros["lost"] else ", which has a number of its own.")
    record = shaped(s, wires, total, seconds, kinds, lines, f, basis, period, d, macros) if wires else None
    if record is None:
        record = {"joules": None, "kind": "unknown", "source": None, "covers": "", "needs": "a simulated run: switching was assumed, which gives watts for a guess and no energy of a piece of work"}
    data = {"process": s.process.kit.name, "corner": s.process.kit.corner, "tool": s.tool, "top": s.top, "wires": s.wires, "period_ns": period, "cycles": last - first if wires else None, "first": first, "watts": total,
            "kinds": [{"id": k, "name": name, "watts": kinds[k]} for k, name in KINDS.items()], "windows": f["windows"], "coverage": got, "basis": basis, "assumed": not wires, "untold": untold,
            "lines": [{"file": k[0], "line": k[1], "source": source(d, k), "watts": v[0], "clock": v[1], "leakage": v[2], "cells": v[3]} for k, v in top[:200]], "energy": record}
    (job.out / "power.json").write_text(json.dumps({**data, "cells": {n: [float(f"{x:.6g}") for x in v] for n, v in cells.items()}}))
    return {"status": "pass" if wires else "unknown", "answer": head[0].upper() + head[1:], "messages": messages, "numbers": numbers, "tables": tables, "caveats": caveats, "data": data,
            "outputs": [{"file": "power.json", "about": "Every cell's power: its clock, its other switching and its leakage, in watts, and the energy of the run as perf/FORMAT.md has it"}]}


def why(c) -> str:
    if c is None:
        return "not known"
    if c.why:
        return "The layout's clock tree" if c.kind == "clock" else f"Added by the layout: {c.why}"
    return "Several lines at once, or its line is lost"


def source(d, at) -> str:
    try:
        return d.text(at[0]).splitlines()[at[1] - 1].strip()[:90]
    except (Refused, IndexError):
        return ""


def within(titles, blocks) -> list:
    out = [(b, sum(w for x, w in blocks.items() if not b or x == b or x.startswith(b + "."))) for b in titles]
    return sorted(out, key=lambda x: -x[1])


def coverage(s, w, f) -> dict:
    """How much of the design's switching comes from the run, and how."""
    nets = [n for n in w.driver if n not in w.clock_nets]
    known = sum(n in w.value for n in nets)
    found, regs = sum(v is not None for v in w.trusted.values()), len(w.bits)
    text = (f"{found:,} of {regs:,} register bits and {w.inputs_found:,} of {w.inputs:,} input bits were found in the simulated run. Each cell's own function then gives the other wires: "
            f"{known / max(1, len(nets)):.1%} of {len(nets):,} are known in every cycle.")
    if w.compared:
        text += f" Checked against the run: of {w.compared:,} values the gates give their registers, {w.differ:,} differ."
    if f["lost"]:
        text += f" OpenSTA didn't recognise {f['lost']:,} pins and guessed those."
    if known < len(nets):
        text += f" For the other {len(nets) - known:,} OpenSTA guesses from the known ones."
    return {"registers": regs, "found": found, "inputs": w.inputs, "inputs_found": w.inputs_found, "wires": len(nets), "known": known, "compared": w.compared, "differ": w.differ, "said": text}


def idle_clocks(s, w, flat, cells, first, last) -> dict:
    """{line: the clock's power in cycles in which none of the line's bits changed}"""
    groups = defaultdict(list)
    for n in w.bits:
        c = s.names.states[n]
        if c.at and n in cells:
            groups[c.at].append(n)
    out = {}
    for at, them in groups.items():
        moved, clock, labels = 0, 0.0, set()
        for n in them:
            clock += cells[n][0]
            labels.add(re.sub(r"(\[\d+\])+$", "", s.names.states[n].label))
            for p in w.outs(n):
                net = flat.cells[n][1].get(p)
                if net and net[0] in w.value:
                    moved |= w.flips(net[0])
        still = 1 - activity.ones(moved >> first & (1 << last - first) - 1) / (last - first)
        out[at] = {"name": ", ".join(sorted(labels)[:3]) + (" …" if len(labels) > 3 else ""), "bits": len(them), "still": still, "watts": clock * still}
    return out


def clock_load(s, flat, period) -> float:
    """Watts to charge the registers' clock pins, without any wire."""
    lib, farads = s.process.library, 0.0
    for n, (kind, pins) in flat.cells.items():
        if n in s.names.states and kind in lib.cells:
            farads += sum(x for p, x in lib.cells[kind].loads.items() if re.fullmatch(r"(CLK|GATE|CP|G)(_?N)?", p)) * 1e-15
    return farads * energy.volts(s) ** 2 / (period * 1e-9)


def memories(job, s, w, first, last, period):
    """Memories that Gates left whole: how often each is used, and what that costs if chip.json gives the energy of a read and a write."""
    if not s.names.macros:
        return None
    rows, watts, sources, lost = [], 0.0, [], []
    given = job.settings.get("macros", {})
    for c in s.names.macros:
        m, name = w.memories.get(c.name) if w else None, c.label.split(".")[-1]
        g = given.get(name) if isinstance(given, dict) else None
        ok = isinstance(g, dict) and all(isinstance(g.get(k), (int, float)) and not isinstance(g.get(k), bool) for k in ("read_pJ", "write_pJ")) and g.get("from")
        used = m and m.writes is not None
        cost = None
        if ok and used and w.n:
            cost = (m.reads * g["read_pJ"] + m.writes * g["write_pJ"]) * 1e-12 / (w.n * period * 1e-9) + float(g.get("leakage_uW", 0)) * 1e-6
            watts += cost
            sources.append(str(g["from"]))
        else:
            lost.append(name)
        rows.append([c.label, c.type, m.reads if used else "not known", m.writes if used else "not known", float(f"{cost * 1e6:.4g}") if cost is not None else "not known"])
    text = ""
    if lost:
        text = (f"The energy of {', '.join(dict.fromkeys(lost))} isn't in these numbers: such a memory is a block of its own, with no power model here. With its data sheet, chip.json can say it: "
                "\"stages\": {\"power\": {\"macros\": {\"" + lost[0] + "\": {\"read_pJ\": …, \"write_pJ\": …, \"leakage_uW\": …, \"from\": \"where that is from\"}}}}.")
    elif sources:
        text = "The energy of the memories left whole is what chip.json gives for each read and write, times how often the run did that. It is not in the average."
    about = "; ".join(dict.fromkeys(sources)) or "counted in the run; no energy is known for them"
    return {"watts": watts, "basis": about, "said": text, "lost": lost,
            "table": {"title": "Memories left whole: not in the numbers above", "columns": ["Memory", "Block", "Reads of another word in the whole run", "Cycles with a write", "µW"], "rows": rows, "source": "estimated" if watts else "simulated", "basis": about}}


def shaped(s, w, total, seconds, kinds, lines, f, basis, period, d, macros) -> dict:
    """The run's energy in the shape every profile here has: perf/FORMAT.md, "Energy and power". Modelled, never measured."""
    joules = total * seconds
    told = [{"file": str(d.path / k[0]) if not str(k[0]).startswith("/") else k[0], "line": k[1], "function": "", "joules": v[0] * seconds, "kind": "modelled", "causes": []} for k, v in lines.items() if isinstance(k, tuple)]
    notes = [s.wires_said, "Glitches are not in it."]
    if not s.layout:
        notes.append("The clock's tree is not in it: it isn't built yet.")
    if macros and macros["lost"]:
        notes.append(f"Not in it: the memories {', '.join(macros['lost'])}.")
    if s.process.kit.real is False:
        notes.append("Nobody makes this process.")
    return {"joules": joules, "kind": "modelled", "source": "simulated", "covers": f"the cells of {s.top} and the wires they drive, not what is around it, in {s.process.kit.name}, {s.process.kit.corner}, by {s.tool}",
            "seconds": seconds, "watts": {"average": total, "peak": max((x["watts"] for x in f["windows"]), default=None), "kind": "modelled"}, "delay": joules * seconds,
            "lines": sorted(told, key=lambda r: -r["joules"]), "parts": [{"name": KINDS[k].lower(), "joules": v * seconds, "kind": "modelled", "shared": False} for k, v in kinds.items()],
            "clock": {"hz": 1e9 / period, "most": None, "kind": "modelled"}, "model": {"name": "the library's energy for each change, times the changes in the run", "error": None, "tested": "not tested against a chip"}, "notes": notes}
