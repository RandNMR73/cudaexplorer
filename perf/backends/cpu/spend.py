"""Where a function's or a program's energy went. The total is macOS's own count for its threads. What each line and cause has of it comes from the prices
in joules.py times what the machine code and the counters say was done, and what that doesn't reach is left unexplained."""
from __future__ import annotations

import statistics
from collections import Counter, defaultdict

import energy
import joules
import pipeline

LEAST = 25                          # samples a line needs before its waiting is shared out by them
COVERS = "macOS's own count for {} on the processor cores, not the memory chips, and without the Mac's idle power"
CAUSE = {"sdiv": "divide", "fdiv": "divide", "atomic": "sync", "chain": "dependency"}


def per_call(text) -> dict | None:
    """The energy of one call, from the samples that ran on performance cores: {joules, low, high, seconds, hz}."""
    got = []
    for x in text.splitlines():
        if x.startswith("@perf joules "):
            calls, ins, cyc, user, sys, nj, ins_e = map(int, x.split()[2:9])
            if nj and ins > 0.9 * (ins + ins_e):
                got.append((nj * 1e-9 / (calls * ins / (ins + ins_e)), cyc / calls, cyc / ((user + sys) * joules.TICK) * 1e9))
    if len(got) < 3:
        return None
    j, hz = sorted(x[0] for x in got), statistics.median(x[2] for x in got)
    return {"each": [(x[0], x[2]) for x in got], "joules": statistics.median(j), "low": j[0], "high": j[-1], "seconds": statistics.median(x[1] for x in got) / hz, "hz": hz}


def needs() -> str:
    """What it would take to have `steady`."""
    if joules.prices():
        return "a clock near those the prices were measured at"
    return "this chip's energy prices, measured once on a calm Mac: python3 perf/backends/cpu/joules.py --measure --keep"


def steady(used) -> dict | None:
    """The energy of a call at one clock, so that two runs can be compared: each sample times what a cycle costs at that clock over what it costs at its own.
    The range covers how far held-back loops came out from themselves when taken from one clock to another, over all sittings, and Low Power Mode, not only the spread of this run.
    None without prices, or when a sample ran at a clock the prices were never measured near."""
    p = joules.prices()
    if not p or not p["clock"] or p["error"].get("clock") is None or any(not p["clock"][0][0] - 0.15 <= hz / 1e9 <= p["clock"][-1][0] + 0.3 for _, hz in used["each"]):
        return None
    wide = max(p["error"]["clock"], joules.MODES)
    got = sorted(j * joules.yardstick(p, p["hz"]) / joules.yardstick(p, hz) for j, hz in used["each"])
    return {"joules": statistics.median(got), "low": got[0] * (1 - wide), "high": got[-1] * (1 + wide), "hz": p["hz"], "kind": "modelled"}


def per_thread(text) -> dict:
    """{thread: {joules, fast, hz}} from the lines shim.c prints."""
    out = {}
    for x in text.splitlines():
        if x.startswith("@perf joules "):
            tid, _, cyc, user, sys, nj, *slow = map(int, x.split()[2:])
            out[tid] = {"joules": (nj + slow[4]) * 1e-9, "fast": nj * 1e-9, "cycles": cyc, "ticks": user + sys}
    return out


def _group(g, prog, price):
    """What one instruction of a group costs, in the yardstick's units: ({cause: units}, {line: units} for what is done, units for the waiting)."""
    ins = g.counts["FIXED_INSTRUCTIONS"]
    rs = [(prog.analyse(r), n) for r, n in g.regions.values() if r.ops]
    rs = [(r, n * len(r.ops) / r.core) for r, n in rs if r.core > 0]
    whole = sum(w for _, w in rs)
    if not ins or not whole:
        return None
    causes, lines, cycles = Counter(), Counter(), g.counts["FIXED_CYCLES"] / ins
    for r, w in rs:
        k = w / whole / len(r.ops)
        single = 1 - 1 / r.lanes if r.lanes > 1 and r.parts.get("scalar") else 0.0          # the part a vector would do without
        for o in r.ops:
            what = joules.kinds(o)
            if o.kind == "load" and joules.chained(o, r):
                what["chain"] = 1
            at = prog.lines.find(o.addr)
            for name, n in what.items():
                e = k * n * price.get(name, 0.0)
                lines[at] += e
                if name in CAUSE:
                    causes[CAUSE[name]] += e
                else:
                    causes["scalar"] += e * single
                    causes["compute"] += e * (1 - single)
    done = sum(causes.values())
    for cause, part in g.split.items():
        causes[cause] += cycles * part * price["cycle"]
    causes[None] += cycles * max(0.0, 1 - sum(g.split.values())) * price["cycle"]           # what these cycles waited for isn't known, but that they were spent is
    waits = {c: g.split.get(c, 0.0) for c in ("l1_miss", "memory")}
    for c, part in waits.items():
        causes[c] += cycles * part * price.get("wait", 0.0)
    causes["branch"] += g.counts["BRANCH_MISPRED_NONSPEC"] / ins * price.get("guess", 0.0)
    causes["l1_miss"] += g.evidence.get("_l2", 0.0) * price.get("l2", 0.0)
    causes["memory"] += g.evidence.get("_far", 0.0) * price.get("memory", 0.0)
    return causes, lines, sum(causes.values()) - done


def share(total, hz, cycles, groups, prog, sampled, file) -> dict:
    """Causes, lines, model and notes for `energy.of`, or a note alone when this chip has no prices.

    `cycles` are those the total was used in; `sampled` is {group key: {line: samples}}.
    """
    p = joules.prices()
    if not p:
        return {"notes": ["This chip has no energy prices yet, so the total isn't split. Measure them once, on a calm Mac: python3 perf/backends/cpu/joules.py --measure --keep"]}
    whole = sum(g.cycles for g in groups.values()) or 1
    unit = joules.yardstick(p, hz) * 1e-9
    causes, lines, why, looks, rough, far = Counter(), Counter(), defaultdict(Counter), Counter(), [], 0.0
    for key, g in groups.items():
        got = _group(g, prog, p["price"]) if key != ("outside",) else None
        if not got:
            continue
        mine, done, waiting = got
        ran = cycles * g.cycles / whole / (g.counts["FIXED_CYCLES"] / g.counts["FIXED_INSTRUCTIONS"]) * (1 - g.unchecked)
        far += ran * g.evidence.get("_far", 0.0)
        turns = ran * unit
        for c, e in mine.items():
            causes[c] += e * turns
        seen = sampled.get(key, {})
        n = sum(seen.values())
        if n < LEAST:
            rough.append(g)
            continue
        for at, k in seen.items():
            looks[at] += k
        for at in {*done, *seen}:
            if at and at[0] == file:
                e = (done[at] + waiting * seen.get(at, 0) / n) * turns
                lines[at] += e
                for c, x in mine.items():           # as the whole loop's: causes aren't told apart line by line
                    why[at][c] += e * x / (sum(mine.values()) or 1)
    said, model = sum(causes.values()), joules.off(p)
    k = min(1.0, total / said) if said else 1.0
    notes = []
    if said and (said > total * (1 + 2 * model) or said < total * (1 - 2 * model) and ("outside",) not in groups):
        notes.append(f"The prices alone would say {energy.amount(said)}, further from the count than their usual error. Trust the order of the lines more than their joules.")
    if rough:
        notes.append("Some code was seen too few times for its lines to have a number.")
    unknown = causes.pop(None, 0.0)
    out = []
    for at, e in lines.most_common(12):
        off = min(1.0, (model ** 2 + 4 / max(1, looks[at])) ** 0.5)
        if e * k >= 0.005 * total:
            out.append({"file": at[0], "line": at[1], "joules": e * k, "low": e * k * (1 - off), "high": min(total, e * k * (1 + off)), "kind": "modelled",
                        "causes": [{"id": c, "share": round(x / e, 3)} for c, x in why[at].most_common(3) if c and x >= 0.01 * e]})
    del unknown                                     # it is in what energy.of works out as unexplained
    line = sum(x["nj"] for x in p.get("line", {}).get("read", {}).values())
    parts = [{"name": "the memory and the way to it, for the lines the program was seen to bring in. Not in the total", "joules": far * line * 1e-9, "kind": "modelled", "shared": False}] if far * line else None
    return {"parts": parts, "causes": [{"id": c, "joules": e * k, "kind": "modelled"} for c, e in causes.items() if e * k > 0.0005 * total], "lines": out, "notes": notes or None,
            "model": {"name": "prices for each kind of instruction, cache line and wrong guess, from small loops measured on this chip", "error": model,
                      "tested": f"{p['tested_on']} loops it wasn't fitted on (at most {p['error']['held_most']:.0%})" + (f" and from one calibration to the next ({p['error']['between']:.0%})" if p["error"].get("between") else ", in one calibration only")}}
