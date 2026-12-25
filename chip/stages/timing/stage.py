"""Timing: how fast the clock can run, by OpenSTA, and which lines of the design set that limit. docs/CHIP_TIMING.md says how it works and how far each number can be trusted."""
from __future__ import annotations

import json
import re
from collections import defaultdict

from chipsuite import asks, stages
from chipsuite.stages import program

from . import netlist, paths, sta

TITLE = "Timing"
ORDER = 85
TOOL = "OpenSTA, which comes with OpenROAD"
SHOWS = ("The fastest clock the design can run at, the time to spare at every register, and the lines that set the limit. "
         "It runs straight after Gates, with the wires guessed. Once Layout has run it uses the real ones, and each answer says which.")
PROVES = "Every path that was checked is this fast by the process's own tables, in one corner, with the wires as said."
PROVES_NOT = ("It is not sign-off: a real chip must also pass with slow and fast transistors, hot and cold, and at other voltages, and those files aren't here. "
              "It says nothing about paths that no clock governs, and nothing was measured on a chip.")
OPTIONS = {"period_ns": sta.PERIOD, "wires": sta.WIRES}
MOST = 12                                                               # paths shown step by step
TRIAL = 100.0                                                           # ns, when nobody said a period: only to find delays, and no slack against it is shown


def tools():
    return [program("openroad", "https://github.com/The-OpenROAD-Project/OpenROAD", ("-version",))]


def run(job):
    d = job.design
    d.check()
    s = sta.Setup(job)
    period = s.asked or TRIAL
    job.say("Asking OpenSTA for every path…")
    flat = netlist.from_verilog((s.layout / "route.v").read_text(), s.top) if s.layout else netlist.from_gates(s.names.modules, s.top, s.names.spelled)
    found = paths.find(job, s, period, bool(s.asked), flat, MOST)
    return told(job, s, period, found)


def count(n, what, many=None):
    return f"{n:,} {what if n == 1 else many or what + 's'}"


def mhz(ns):
    return round(1000 / ns, 1 if ns > 10 else 0)


def twice(ns):
    """A period to begin with: easy to meet, and with room for the wires."""
    return float(f"{2 * ns:.2g}") if ns else None


def told(job, s, period, f):
    d, basis = job.design, s.basis
    messages, caveats, tables = [], [], []
    clocked, given = s.clock is not None, bool(s.asked)
    est = lambda name, value, unit: {"name": name, "value": value, "unit": unit, "source": "estimated", "basis": basis}                 # noqa: E731
    numbers = []

    def say(level, code, text, at=None, **more):
        messages.append({"level": level, "code": code, "text": text, "file": at[0] if at else None, "line": at[1] if at else None, **more})
    inside = f["ends"]["max"]["inside"]
    fastest = f["fastest"]
    # what isn't checked comes first: a number beside it could look like all is well
    if not clocked:
        say("error" if f["unclocked"] else "warning", "NOCLOCK", f"No clock: {s.no_clock}. " + (f"{count(len(f['unclocked']), 'register')} can't be checked at all." if f["unclocked"] else
            "The design has no registers, so there is only the delay from its inputs to its outputs.") + (" Name it in chip.json: \"clock\": \"clk\"." if f["unclocked"] else ""))
    elif not given:
        say("warning", "NOPERIOD", "Nobody said how fast the clock should be, so nothing here passes or fails.", help=asks("period_ns", twice(f["fastest"]), "twice the shortest it can have", always="period_ns"))
    if clocked and f["unclocked"]:
        by = defaultdict(list)
        for c in f["unclocked"]:
            by[c.at].append(c.label or c.name)
        for at, names in sorted(by.items(), key=str)[:20]:
            say("warning", "UNCLOCKED", f"{', '.join(names[:4])}{' …' if len(names) > 4 else ''}: {count(len(names), 'register')} that {s.clock} doesn't reach. No path to or from {'it' if len(names) == 1 else 'them'} is checked.", at)
    for loop in f["loops"][:10]:
        say("warning", "LOOP", f"Logic that depends on itself was cut open at {loop}, so the path through it isn't checked.")
    if s.names.macros:
        what = ", ".join(sorted({m.type for m in s.names.macros})[:4])
        caveats.append(f"No path into or out of {count(len(s.names.macros), 'memory', 'memories')} left whole ({what}) is checked: there is no timing for such a block here. The real limit may be there.")
    limit = None
    if clocked and fastest:
        limit = max(fastest, f["pulse"])
        numbers += [est("Fastest clock", mhz(limit), "MHz"), est("… its period", round(limit, 3), "ns")]
    if given and clocked:
        numbers.append({"name": "Clock asked for", "value": round(period, 4), "unit": "ns", "source": "counted"})
        for way, name in (("max", "Setup slack, the worst"), ("min", "Hold slack, the worst")):
            if f["ends"][way]["inside"]:
                numbers.append(est(name, round(f["ends"][way]["inside"][0]["slack"], 3), "ns"))
        late, early = ([e for e in f["ends"][w]["inside"] if e["slack"] < 0] for w in ("max", "min"))
        for e in once(late):
            say("error", "SETUP", f"Too slow by {-e['slack']:.3f} ns: from {e['from']['text']} to {e['to']['text']}{alike(e, late)}.", e["to"]["at"])
        for e in once(early):
            say("error", "HOLD", f"Too fast by {-e['slack']:.3f} ns: {e['to']['text']} would take the next value of {e['from']['text']} one cycle early{alike(e, early)}. A slower clock doesn't help.", e["to"]["at"])
    if f["slews"] or f["loads"]:
        worst = f["slews"][:1] or f["loads"][:1]
        cell, pin = s.names.of_pin(worst[0][0])
        say("warning", "OVERLOADED", f"{count(len(f['slews']) + len(f['loads']), 'pin')} past what the library's tables cover (edges too slow, or too much load), so times there are read off the end of a table. The worst is "
            f"{(cell.label or cell.name) + ', pin ' + pin if cell else pin}" + (f", {cell.type}" if cell else "") + "." + ("" if s.layout else " Layout puts buffers at such places, so after it the limit can be elsewhere."), cell.at if cell else None)
    # the ports, held against an assumption unless chip.json says better
    ports = f["ends"]["max"]["ports"]
    said_in, said_out = s.io_delay("input_delay_ns", period)[1], s.io_delay("output_delay_ns", period)[1]
    if clocked and given and ports:
        numbers.append(est("Slack at the ports" + ("" if said_in and said_out else ", assumed"), round(ports[0]["slack"], 3), "ns"))
        if ports[0]["slack"] < 0:
            e = ports[0]
            say("error" if said_in and said_out else "warning", "PORTS", f"From {e['from']['text']} to {e['to']['text']} is too slow by {-e['slack']:.3f} ns" +
                ("." if said_in and said_out else ", if a fifth of the period is needed outside the design. That share is assumed."), e["to"]["at"] or e["from"]["at"])
        if not (said_in and said_out):
            caveats.append("Nobody said when inputs arrive or when outputs are needed. A fifth of the period is assumed for each, and the ports have a number of their own. "
                           "chip.json can say it: \"stages\": {\"timing\": {\"input_delay_ns\": 0.5, \"output_delay_ns\": 0.5}}.")
    elif ports and clocked:
        caveats.append(f"{count(len(ports), 'path')} between ports and registers {'has' if len(ports) == 1 else 'have'} no limit: that needs a period, and when inputs arrive and outputs are needed.")
    caveats = [s.wires_said, sta.CORNER.format(corner=s.process.kit.corner), *caveats]
    if clocked and s.wires != "routed":
        caveats.append("The clock reaches every register at the same moment here, since its tree isn't built yet. Hold slack and skew mean something only after Layout.")
    others = [x.name for x in d.path.glob("*.sdc")]
    if others:
        caveats.append(f"{', '.join(others)} isn't used: such a file is a program, and this stage doesn't run one from a design's folder. False paths and paths of several cycles can't be said yet, so each counts as one cycle.")
    if not s.process.kit.real:
        caveats.append(f"{s.process.kit.name} is a process for teaching: no factory makes it. Use it to compare versions.")
    # lines: where paths end, where they begin
    if inside:
        tables += [by_line(inside, period, "to", "Lines where paths end: change the slowest first", basis, given), by_line(inside, period, "from", "Lines where paths begin", basis, given)]
    elif ports:
        tables.append(by_line(ports, period, "to", "Paths between ports", basis, given and clocked))
    if f["paths"]["max"]:
        tables.append(spent(f["paths"]["max"][0], basis))
    if f["tree"]:
        t = f["tree"]
        numbers += [est("Clock reaches registers after", round(t["last"], 3), "ns"), est("Clock skew", round(t["last"] - t["first"], 3), "ns")]
    work = workload(job, s.asked if given and clocked else None, limit)
    if work:
        numbers += [{"name": "Cycles of the simulated run", "value": work["cycles"], "source": "simulated"}] + [est(f"Time of that run at {w['at']}", *scaled(w["ns"])) for w in work["times"]]
        caveats.append("The time of the simulated run is its cycles times the clock's period. It takes for granted that the run's surroundings, such as main memory, need as many cycles at that clock as the testbench gave them.")
    setup_bad = any(m["code"] == "SETUP" for m in messages)
    hold_bad = any(m["code"] == "HOLD" for m in messages)
    ports_bad = any(m["code"] == "PORTS" and m["level"] == "error" for m in messages)
    if not clocked:
        status = "unknown"
        answer = f"Not checked: {s.no_clock}." if f["unclocked"] else (f"No clock and no registers. The slowest way through takes {ports[0]['delay']:.2f} ns." if ports else "There is nothing to time.")
    elif not inside:
        status = "unknown"
        answer = "No path runs from one register to another, so the clock has no limit inside the design" + (f". The slowest path at its ports takes {ports[0]['delay']:.2f} ns." if ports else ".")
        if s.names.macros:
            answer += f" The paths of {count(len(s.names.macros), 'memory', 'memories')} left whole aren't known."
    else:
        worst = inside[0]
        where = f"The limit is the path from {worst['from']['text']} to {worst['to']['text']}" + (f", {worst['to']['at'][0]}:{worst['to']['at'][1]}" if worst["to"]["at"] else "") + "."
        if limit > fastest:
            where = "The limit is how short a pulse of the clock the registers can see."
        speed = f"at most {mhz(limit):g} MHz ({limit:.2f} ns), {s.wires_short}"
        if not given:
            status, answer = "unknown", f"No period was asked for, so nothing passes or fails. The design could run {speed}. {where}"
        else:
            status = "fail" if setup_bad or hold_bad or ports_bad else "pass" if not f["unclocked"] and not s.names.macros else "unknown"
            verdict = (f"Too slow for {period:g} ns by {-worst['slack']:.2f} ns" if setup_bad else f"Meets {period:g} ns between registers with {worst['slack']:.2f} ns to spare")
            if hold_bad and not setup_bad:
                verdict = f"{count(len(once(early, 10 ** 9)), 'group')} of registers would take a value too early (hold), at any clock"
            if status == "unknown":
                verdict += ", but the paths of " + " and ".join(x for x in (count(len(f["unclocked"]), "register") if f["unclocked"] else "", count(len(s.names.macros), "memory", "memories") if s.names.macros else "") if x) + " can't be checked"
            answer = f"{verdict}. It can run {speed}. {where}"
    data = {"process": s.process.kit.name, "corner": s.process.kit.corner, "tool": s.tool, "top": s.top, "wires": s.wires, "wires_said": s.wires_said, "clock": s.clock, "period": period if given and clocked else None, "fastest": limit,
            "histogram": histogram(inside, period, given), "ports": histogram(ports, period, given and clocked), "paths": f["paths"], "tree": f["tree"], "unclocked": len(f["unclocked"]), "ends": len(inside), "workload": work, "basis": basis}
    (job.out / "timing.json").write_text(json.dumps({**data, "ends": f["ends"]}))
    return {"status": status, "answer": answer, "messages": messages, "numbers": numbers, "tables": tables, "caveats": caveats, "data": data,
            "outputs": [{"file": "timing.json", "about": "Every end with its slack, and the slowest paths step by step"}]}


def once(ends, most=8) -> list:
    """The worst end of each line."""
    out = {}
    for e in ends:
        out.setdefault(e["to"]["group"], e)
    return list(out.values())[:most]


def alike(e, ends) -> str:
    n = sum(x["to"]["group"] == e["to"]["group"] for x in ends) - 1
    return f", and {n:,} more like it" if n else ""


def scaled(ns) -> tuple:
    for unit, by in (("s", 1e9), ("ms", 1e6), ("µs", 1e3)):
        if ns >= by:
            return round(ns / by, 3), unit
    return round(ns, 3), "ns"


def by_line(ends, period, side, title, basis, given) -> dict:
    """One row for each line that ends (or begins) paths, the slowest first."""
    rows, order = {}, []
    for e in ends:
        g = e[side]["group"]
        if g not in rows:
            rows[g] = {"worst": e, "ends": 0, "late": 0}
            order.append(g)
        rows[g]["ends"] += 1
        rows[g]["late"] += e["slack"] < 0
    out = []
    for g in order[:30]:
        e, at = rows[g]["worst"], rows[g]["worst"][side]["at"]
        name = e[side]["text"]
        cell = {"text": f"{at[0]}:{at[1]}", "file": at[0], "line": at[1]} if at else name if e[side]["port"] else "not known"
        out.append([cell, re.sub(r"(\[\d+\])+$", "", name), e["from" if side == "to" else "to"]["text"], rows[g]["ends"], *([rows[g]["late"], round(e["slack"], 3)] if given else []), round(e["needs"], 3)])
    return {"title": title, "source": "estimated", "basis": basis, "rows": out,
            "columns": ["Line", "Register" if side == "to" else "From", "Slowest from" if side == "to" else "Slowest to", "Ends", *(["Too slow", "Slack ns"] if given else []), "Period it needs, ns"]}


def spent(path, basis) -> dict:
    """The slowest path's time by the lines it runs through."""
    by, total = defaultdict(lambda: [0.0, 0.0, 0]), 0.0
    for st in path["steps"]:
        key = tuple(st["at"]) if st["at"] else ("one of " + ", ".join(st["lines"]) if st["lines"] else st["why"] or "not known")
        by[key][0] += st["cell_ns"]
        by[key][1] += st["wire_ns"]
        by[key][2] += 1
        total += st["cell_ns"] + st["wire_ns"]
    total += path["last_wire_ns"] + path["check_ns"]
    rows = [[{"text": f"{k[0]}:{k[1]}", "file": k[0], "line": k[1]} if isinstance(k, tuple) else k, n, round(c, 3), round(w, 3), f"{(c + w) / total:.0%}"] for k, (c, w, n) in by.items()]
    rows.append(["the register at its end: how early its input must be there" if not path["to"]["port"] else "outside", 1, round(path["check_ns"], 3), round(path["last_wire_ns"], 3), f"{(path['check_ns'] + path['last_wire_ns']) / total:.0%}"])
    rows.sort(key=lambda r: -(r[2] + r[3]))
    return {"title": f"Where the slowest path's time goes: {path['from']['text']} to {path['to']['text']}", "columns": ["Line", "Cells", "In cells, ns", "In wires, ns", "Of it"], "rows": rows, "source": "estimated", "basis": basis}


def histogram(ends, period, given):
    """How many ends have how much slack; without a period, how long a period each needs."""
    if not ends:
        return None
    values = [e["slack"] if given else e["needs"] for e in ends]
    lo, hi = min(values), max(values)
    step = next((x for x in (m * 10 ** p for p in range(-4, 4) for m in (1, 2, 5)) if (hi - lo) / x <= 24), 1)
    first = int(lo // step)
    bins = defaultdict(int)
    for v in values:
        bins[int(v // step) - first] += 1
    n = int(hi // step) - first + 1
    return {"of": "slack" if given else "needs", "step": step, "from": round(first * step, 6), "bins": [bins[i] for i in range(n)]}


def workload(job, period, limit):
    """The simulated run's cycles as time, if Simulate has run on these files."""
    got = stages.kept(job.design, "simulate")
    if not got or got["stale"] or got["status"] == "fail" or not got["data"].get("recording"):
        return None
    cycles = next((n["value"] for n in got["numbers"] if n["name"] in ("Cycles", "Cycles recorded")), None)
    times = [{"at": "the fastest clock" if x else "the clock asked for", "ns": cycles * p} for p, x in ((period, False), (limit, True)) if p] if cycles else []
    return {"cycles": cycles, "times": times} if times else None
