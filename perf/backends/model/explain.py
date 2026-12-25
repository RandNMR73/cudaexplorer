"""From LLVM's model of one loop, and an emulator's count, to a record (perf/FORMAT.md). Nothing here is a time, and nothing here is measured."""
from __future__ import annotations

import hashlib
import re

import energy

DIVIDES = re.compile(r"^v?f?(div|sqrt|rem)|^[us]div|^i?div|^v?(div|sqrt)[ps][sdh]|^vf?r?div|^vrem")
IN_ORDER = re.compile(r"^vfw?redosum|^fadda")            # adds a whole vector one element after another: the chain is inside one instruction
MOST = 1 << 22


def why(request, across) -> dict:
    core, path, goals = across.core, request.path, across.core.TARGETS
    if request.threads:
        raise ValueError("The model is of one core, so it takes no threads.")
    chips = [k for k, t in goals.items() if t.get("chip") and t.get("table")]
    if not request.target:
        raise ValueError(f"Say which processor, with --target: {', '.join(chips)}.")
    if request.target not in chips:
        raise ValueError(f"There is no model for {request.target}. There is one for {', '.join(chips)}.")
    given = dict(request.inputs)
    n, run = given.pop("n", None), given.pop("run", True)
    if given or n is not None and (not isinstance(n, int) or not 1 <= n <= MOST) or not isinstance(run, bool):
        raise ValueError(f"It takes --set n=COUNT, from 1 to {MOST:,}, and --set run=false for the model alone.")
    lang, goal = "c" if path.suffix.lower() == ".c" else "c++", goals[request.target]
    source = path.read_text(encoding="utf-8")
    try:
        built = core.compile_kernel(source, "clang", request.target, "-O3", lang, function=request.function)
        if not built["ok"]:
            first = next(x for x in built["problems"] if x["level"] == "error")
            raise ValueError(f"line {first['line']}: {first['text']}")
        row = across.one(source, request.target, "-O3", lang, request.function)
        if "error" in row:
            raise ValueError(row["error"])
        loop, timing = row.get("loop"), row["timing"]
        if not loop or timing.get("cycles") is None:
            raise ValueError(f"There is nothing to model for {goal['label']}: {timing.get('why', 'this build has no loop')}")
        m = core.model(built["rows"], loop["start"], loop["end"], built["arch"], goal["cpu"])
        ran = across.tried(source, request.target, "-O3", lang, n, request.function) if run else {"kind": None, "why": "it was asked not to run"}
    except core.Refused as err:
        raise ValueError(str(err)) from None
    return record(path, source, request, goal, built, row, m, ran)


def _causes(m, rows):
    """What sets the length of the loop in the model: a chain of results, division, or simply the units there are."""
    cycles, least = m["cycles"], min(m["cycles"], m["throughput"])
    out, busy = [], max(m["ports"], key=lambda p: p["use"], default=None)
    chain = (cycles - least) / cycles
    if chain > 0.005:
        out.append({"id": "dependency", "share": chain, "source": "modelled", "detail": "waiting for an earlier result, in the model", "evidence": f"the core's units could do one turn of the loop in {least:.2f} cycles and the model takes {cycles:.2f}; its own words: {m['limit']['text']}"})

    def held(kind):
        """How much of the busiest unit's work is instructions of this kind."""
        return sum(r["ports"].get(str(busy["index"]), r["ports"].get(busy["index"], 0)) for r in m["rows"] if kind.match(rows[r["row"]]["op"])) / busy["use"] if busy and busy["use"] else 0
    work = {"id": "compute", "detail": "the core's units at work, in the model", "evidence": f"{m['uops']:g} operations a turn; the busiest unit, {busy['name'] if busy else 'none'}, takes {busy['use'] if busy else 0:.2f} cycles of it"}
    if held(DIVIDES) > 0.5:
        work = {"id": "divide", "detail": "division, in the model", "evidence": f"{held(DIVIDES):.0%} of the work of the busiest unit, {busy['name']}, is division or square roots"}
    elif held(IN_ORDER) > 0.5:
        work = {"id": "dependency", "detail": "a sum in strict order, in the model", "evidence": f"{held(IN_ORDER):.0%} of the work of the busiest unit, {busy['name']}, is an instruction that adds one element after another"}
        if out:
            work["evidence"], chain, least = f"{work['evidence']}; {out.pop()['evidence']}", 0, cycles
    out.append({**work, "share": least / cycles, "source": "modelled"})
    return sorted(out, key=lambda c: -c["share"])


def record(path, source, request, goal, built, row, m, ran):
    each, causes, rows = row["elements"], _causes(m, built["rows"]), built["rows"]
    cycles = m["cycles"] / each if each else m["cycles"]
    unit = "modelled cycles per element" if each else "modelled cycles per turn of the loop"
    by = {}
    for r in m["rows"]:
        if rows[r["row"]].get("line"):
            by[rows[r["row"]]["line"]] = by.get(rows[r["row"]]["line"], 0) + r["uops"]
    ops = sum(by.values()) or 1
    timing = row["timing"]
    caveats = ["Nothing was timed. The cycles are LLVM's model of one loop on this core: every load hits the first cache, every branch is guessed right, and nothing else runs. Memory, waiting and the rest of the program aren't in them.",
               f"The model uses LLVM's timing table for {timing['table']}" + (", which is this chip's own." if timing["own"] else ", which is another chip's: the units and times are that one's."),
               *dict.fromkeys(x for x in (timing.get("warn"), timing.get("doubt"), goal.get("note")) if x)]
    if row.get("nested"):
        caveats.append("The loop is inside another one, whose own work isn't modelled.")
    said = ""
    if ran.get("kind") and ran.get("instructions") is not None:
        good = {True: "with the right result", False: "with a WRONG result"}.get(ran.get("ok"), "and its result wasn't checked")
        said = f" In {ran['label']} the whole call ran {ran['instructions']:,} instructions."
        caveats.append(f"The build ran in {ran['label']} at n = {ran['n']:,}, {good}: {ran['instructions']:,} instructions in the whole call, {ran['instructions'] / ran['n']:.2f} for each element. That is a {'translated' if ran['kind'] == 'translated' else 'simulated'} count and says nothing of how fast the chip is.")
        caveats += [str(x) for x in ran.get("notes", [])]
    elif ran.get("kind"):
        caveats.append(f"The build ran in {ran.get('label', 'Rosetta 2')}, {'with the right result' if ran.get('ok') else 'with a result that is wrong or was not checked'}. Its time there is not this chip's, so it isn't shown.")
    else:
        caveats.append(f"The build was not run, so no instructions were counted: {ran.get('why', 'nothing here can run it')}.")
    top, function = causes[0], built["plan"].get("function") or request.function or "kernel"
    return {"format": 1, "backend": "model", "target": {"name": goal["label"], "detail": f"{row['command']}; modelled, not a machine"},
            "subject": {"file": str(path), "function": function, "digest": hashlib.sha256(source.encode()).hexdigest()},
            "workload": {"inputs": {"n": ran["n"]} if ran.get("n") else {}, "generated": True},
            "metric": {"name": "one loop, in LLVM's model", "unit": unit, "value": cycles, "low": cycles, "high": cycles, "samples": 1, "source": "modelled"},
            "limit": {"value": min(m["throughput"], m["cycles"]) / (each or 1), "unit": unit, "reason": "the busiest unit in the model", "source": "modelled"},
            "causes": causes, "unexplained": max(0.0, 1 - sum(c["share"] for c in causes)), "moves": [], "spans": [],
            "units": [{"id": p["name"], "kind": "unit of the core", "parent": None, "busy": min(1.0, p["use"] / m["cycles"]), "share": 0, "causes": [], "source": "modelled"} for p in m["ports"]],
            "lines": [{"file": str(path), "line": n, "share": v / ops, "causes": [], "source": "modelled", "function": function} for n, v in sorted(by.items(), key=lambda x: -x[1])],
            "advice": _advice(causes), "energy": energy.unknown("the machine itself, with its own energy counter or a power meter: neither LLVM's model nor an emulator has one"), "caveats": caveats,
            "answer": f"Modelled, not measured: {goal['label']} would take about {cycles:.3g} cycles for {'one element' if each else 'one turn'} of this loop if all its data were in the first cache. In the model {top['share']:.0%} of that is "
                      + {"dependency": "waiting for an earlier result", "divide": "division", "compute": "work its units have to do"}[top["id"]] + "." + said}


def _advice(causes):
    share = {c["id"]: c["share"] for c in causes}
    if share.get("dependency", 0) >= 0.2:
        return [{"cause": "dependency", "try": "Keep several independent sums and add them at the end, or let the compiler: -ffast-math when rounding may change.", "predicted": None, "at_most": share["dependency"] if share["dependency"] < 0.95 else None, "why": "In the model each turn waits for the one before it."}]
    if share.get("divide", 0) >= 0.2:
        return [{"cause": "divide", "try": "Divide by a constant, or multiply by a reciprocal worked out once.", "predicted": None, "at_most": share["divide"], "why": "The model's divider takes one division at a time."}]
    return []
