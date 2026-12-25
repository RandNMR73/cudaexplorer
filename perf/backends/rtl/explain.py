"""From a program to a record (perf/FORMAT.md), and the recordings the page and the terminal read."""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import time
from collections import defaultdict
from functools import lru_cache
from pathlib import Path

from . import build, design, trace

SPANS = 300


def pick(path, target=None) -> tuple:
    """(design, target id). With no target, the only design that takes the file, or the first. A target is an id that `rtl list` shows or the path of
    a design's folder; +NAME=VALUE,... after it gives the design's parameters other values."""
    if (target or "").startswith("waves:"):
        raise LookupError("This is a testbench's run. Run it again where it came from: the chip suite, /chip/, or python3 explorer.py chip simulate.")
    name, values = design.split(target or "")
    if "/" in name:
        d = design.load(target)
        return d, next(iter(d.get("TARGETS")))
    every = {}
    broken = []
    for n in design.names():
        try:
            d = design.load(n)
        except design.Wrong as err:
            broken.append(str(err))
            continue
        every.update({t: d for t in d.get("TARGETS")})
    if values and name in every:
        d = design.load(every[name].name + design.tail(values))
        return d, name + design.tail(values)
    if target:
        if target not in every:
            raise LookupError(f"There is no target {target}. There are: {', '.join(every) or 'none'}." + "".join("\n" + b for b in broken))
        return every[target], target
    suffix = Path(path).suffix.lower()
    fits = [t for t, d in every.items() if suffix in d.get("SUFFIXES", ())]
    if not fits:
        known = "; ".join(f"{t} takes {' '.join(d.get('SUFFIXES', ())) or 'any file, when named'}" for t, d in every.items())
        raise LookupError(f"No design here takes {suffix or 'a file with no suffix'}. {known}. Name one with --target.")
    return every[fits[0]], fits[0]


def run(path, function=None, target=None, inputs=None, threads=None, window=(0, trace.WINDOW), most=None) -> dict:
    """Simulate a program and keep the recording. Returns what is needed to read it, with the folder it is in."""
    path = Path(path).resolve()
    d, target = pick(path, target)
    build.build(d, target)
    d.module.ROOT = build.source_root(d)
    loaded = d.ready().load(path, function, dict(inputs or {}), threads)
    source = path.read_bytes()
    ident = hashlib.sha256(json.dumps([build.digest(d, target), target, hashlib.sha256(source).hexdigest(), path.name, loaded["function"], loaded["inputs"], threads],
                                      sort_keys=True).encode()).hexdigest()[:16]
    runs = build.home() / "runs"
    runs.mkdir(parents=True, exist_ok=True)
    into = runs / f".{ident}.{os.getpid()}.{time.monotonic_ns()}"
    try:
        got = build.simulate(d, target, loaded, into, window, most)
        dumps = got.pop("dumps")
        wrong = d.module.check(loaded, dumps) if got["done"] and hasattr(d.module, "check") else None
        answer = d.module.answer(loaded, dumps) if got["done"] and hasattr(d.module, "answer") else None
        note = {"id": ident, "design": d.name, "target": target, "file": str(path), "name": path.name, "digest": hashlib.sha256(source).hexdigest(),
                "function": loaded["function"], "inputs": loaded["inputs"], "asked": dict(inputs or {}), "generated": bool(loaded.get("generated")), "threads": threads,
                "rows": loaded["rows"], "used": loaded.get("used", {}), "counted": d.module.counted(loaded, dumps) if got["done"] and hasattr(d.module, "counted") else [], "window": [window[0], min(window[1], got["cycles"])], "wrong": wrong,
                "source": source.decode("utf-8", "replace"), "answer": hashlib.sha256(json.dumps(answer).encode()).hexdigest() if answer is not None else None, **got}
        (into / "run.json").write_text(json.dumps(note))
        final = runs / ident
        shutil.rmtree(final, ignore_errors=True)
        os.replace(into, final)
    finally:
        shutil.rmtree(into, ignore_errors=True)
    build.trim(runs, build.KEEP_RUNS)
    return note


def kept(ident) -> dict:
    """A recording made earlier."""
    file = build.home() / "runs" / Path(str(ident)).name / "run.json"
    if not file.exists():
        raise LookupError("That recording is gone; only the newest are kept. Run the program again.")
    return json.loads(file.read_text())


def record_file(note) -> Path:
    return build.home() / "runs" / note["id"] / "record.bin"


@lru_cache(4)
def _whole(ident, name, cycles, window, _when):
    return trace.account(design.load(name), build.home() / "runs" / ident / "record.bin", cycles, window)


@lru_cache(8)
def _part(ident, name, cycles, window, first, when):
    return trace.account(design.load(name), build.home() / "runs" / ident / "record.bin", cycles, window, _whole(ident, name, cycles, first, when))


def accounted(note, window=None):
    """The account of a recording, with its instructions between two cycles. The first call reads it all; another window reads only what it needs."""
    who, first, when = (note["id"], note["design"], note["cycles"]), tuple(note["window"]), record_file(note).stat().st_mtime_ns
    return _whole(*who, first, when) if window is None or tuple(window) == first else _part(*who, tuple(window), first, when)


def rule_of(s, group, r) -> dict | None:
    return None if r == trace.UNKNOWN else s[("work", "waits", "idle")[group]][r]


def alive_slots(note, a) -> dict:
    return {k: v for k, v in trace.shares(a).items() if v["alive"]}


def split(note, a) -> dict:
    """Where the slot-cycles went: {cause: {share, details: {detail: cycles}}}, `unexplained`, and the same by line."""
    s = a.design.get("ISSUE")
    slots = alive_slots(note, a)
    whole = len(slots) * a.cycles or 1
    causes, lines, unknown = defaultdict(lambda: defaultdict(float)), defaultdict(lambda: defaultdict(float)), 0.0
    line_of = {r["pc"]: r["line"] for r in note["rows"]}

    def give(cause, detail, cycles, pc):
        causes[cause][detail] += cycles
        lines[line_of.get(pc)][cause] += cycles
    for v in slots.values():
        for (group, r, pc), n in v["took"].items():
            rule = rule_of(s, group, r)
            if rule is None:
                unknown += n
            else:
                give(rule["cause"], rule["detail"], n, pc)
        for pc, n in v["off"].items():
            give("divergence", s.get("lanes_word", "lanes that are off"), n, pc)
    return {"whole": whole, "slots": slots, "causes": causes, "unexplained": unknown / whole, "lines": lines}


def limit(a, slots) -> dict | None:
    """The least cycles this work could take: the busiest thing it can't do without, if it never waited."""
    per, out = defaultdict(float), []
    for x in a.limits:
        if x["shared"]:
            out.append((x["count"], x["reason"]))
        else:
            per[x["reason"]] += x["count"]
    out += [(v / max(1, len(slots)), k) for k, v in per.items()]
    if not out or max(out)[0] <= 0:
        return None
    value, reason = max(out)
    return {"value": round(min(value, a.cycles), 1), "unit": "cycles", "reason": reason, "source": "modelled"}


def predicted(share, also=0.0) -> dict:
    """The new cost over the old if the advice works. At worst 60% of these waits stay or uncover others. At best all go, and with them what the advice says
    goes too (`also`) and a quarter of the rest, because a rewrite often needs fewer instructions."""
    return {"low": round(max(0.02, (1 - share - also) * 0.75), 3), "high": round(1 - share * 0.4, 3)}


def why(request) -> dict:
    path = Path(request.path).resolve()
    if request.threads is not None and request.threads < 1:
        raise ValueError("threads must be 1 or more.")
    note = run(path, request.function, request.target, request.inputs, request.threads, most=request.options.get("max_cycles"))
    if note["wrong"]:                                                   # a wrong answer has no speed; the recording stays, to look into
        raise build.Failed(f"{note['name']}: {note['wrong']} It is recording {note['id']}: python3 explorer.py rtl open {note['id']}")
    return record_of(note, str(request.path))


def record_of(note, file=None) -> dict:
    if "sites" in note:                                                 # a testbench's run (waves.py): signals, and no reasons
        from . import waves
        return waves.record_of(note)
    d = design.load(note["design"])
    file = file or note["file"]
    a = accounted(note)
    s, got = d.get("ISSUE"), split(note, a)
    cycles, whole, text = a.cycles, got["whole"], {r["line"]: r["text"] for r in note["rows"]}
    source_lines = note["source"].splitlines()

    def written(line):
        return source_lines[line - 1].strip() if line and 0 < line <= len(source_lines) else text.get(line, "")
    causes = []
    for c, details in got["causes"].items():
        total, ranked = sum(details.values()), sorted(details.items(), key=lambda x: -x[1])
        rest = "; ".join(f"{k}, {v / whole:.1%}" for k, v in ranked[1:4])
        causes.append({"id": c, "share": round(total / whole, 6), "source": "simulated", "detail": ranked[0][0],
                       "evidence": f"{total:,.0f} of {whole:,} {s['kind']}-cycles, counted one by one" + (f"; of these {rest}" if rest else "")})
    causes.sort(key=lambda c: -c["share"])
    unexplained = round(max(0.0, 1 - sum(c["share"] for c in causes)), 6)
    lines = []
    for line, by in got["lines"].items():
        if line is None:
            continue
        total = sum(by.values())
        lines.append({"file": file, "line": line, "share": round(min(1, total / whole), 6), "source": "simulated",
                      "causes": [{"id": k, "share": round(v / total, 6)} for k, v in sorted(by.items(), key=lambda x: -x[1])]})
    lines.sort(key=lambda x: -x["share"])

    units = [{"id": "chip", "kind": "design", "parent": None, "busy": 1, "share": 1, "causes": [], "source": "simulated"}]
    issued = sum(len(u["issues"]) for u in a.issuers) or 1
    slots = trace.shares(a)
    if {u["slot"] for u in a.issuers} != {u["unit"] for u in a.issuers}:
        for name, v in slots.items():
            units.append({"id": name, "kind": s.get("slot_kind", "issue slot"), "parent": "chip", "busy": round(min(1, v["issued"] / cycles), 6), "share": round(v["issued"] / issued, 6),
                          "causes": by_cause(s, v["took"], cycles), "source": "simulated"})
    for u in a.issuers:
        own = defaultdict(float)
        for x in u["segments"]:
            own[(x[2], x[3], 0)] += x[1] - x[0]
        for _, r, _, _ in u["issues"]:
            own[(0, r, 0)] += 1
        units.append({"id": u["unit"], "kind": u["kind"], "parent": u["parent"], "busy": round(min(1, len(u["issues"]) / cycles), 6), "share": round(len(u["issues"]) / issued, 6),
                      "causes": by_cause(s, own, cycles), "source": "simulated"})
    alike, parts = defaultdict(float), [*a.parts, *({**p, "busy": p["cycles"] / (cycles or 1)} for p in note.get("counted", ()))]
    for p in parts:
        alike[p["kind"]] += p["busy"]
    todo = [{"id": p["unit"], "kind": p["kind"], "parent": p["parent"], "busy": round(min(1, p["busy"]), 6),
             "share": round(p["busy"] / alike[p["kind"]], 6) if alike[p["kind"]] else 0, "causes": waits_of(p), "source": "simulated"} for p in parts]
    left = {u["id"] for u in todo}

    def under(parent):                                                  # each unit after its parent, and beside it
        for u in [u for u in todo if u["parent"] == parent]:
            left.discard(u["id"])
            at, inside = 0, {parent}
            for i, x in enumerate(units):                               # after all that is inside the parent, so that nothing is parted from its own
                if x["id"] in inside or x["parent"] in inside:
                    at = i
                    inside.add(x["id"])
            units.insert(at + 1, u)
            under(u["id"])
    for name in [u["id"] for u in units]:
        under(name)
    if left:
        raise design.Wrong(f"PARTS: {', '.join(sorted(left))}: the parent is not a unit.")
    hz = d.get("CLOCK_HZ")
    spans = spans_of(a, s, hz)
    moves = [{"from": m["from"], "to": m["to"], "bytes": m["bytes"], "busy": round(min(1, m["busy"]), 6), "limit": m["most"] * hz if m["most"] else None, "source": "simulated"}
             for m in a.moves if m["bytes"]]

    top = causes[0]
    worst = next((x["line"] for x in sorted(lines, key=lambda x: -x["share"] * next((c["share"] for c in x["causes"] if c["id"] == top["id"]), 0))), None)
    where = f", more at line {worst} than at any other: {written(worst)[:60].rstrip(' ;{')}" if worst else ""
    if top["id"] == "compute" and top["share"] > unexplained:
        answer = f"{'Most' if top['share'] >= 0.5 else 'The largest part'} of the time is useful work: {top['share']:.0%} of the {s['kind']}-cycles start some."
        rest = next((c for c in causes[1:] if c["share"] >= 0.05), None)
        answer += f" The largest loss is {rest['id']}, {rest['share']:.0%}: {rest['detail']}." if rest else ""
    else:
        answer = f"{top['share']:.0%} of the {s['kind']}-cycles go to {top['id']} ({top['detail']}){where}." + (f" More of them, {unexplained:.0%}, are unexplained." if unexplained > top["share"] else "")
    advice = []
    for c in causes:
        if c["id"] != "compute" and c["share"] >= 0.05 and c["id"] in d.get("ADVICE", {}):
            tip = d.get("ADVICE")[c["id"]]
            also = sum(x["share"] for x in causes if x["id"] in tip.get("also", ()))
            advice.append({"cause": c["id"], "try": tip["try"], "predicted": predicted(c["share"], also), "why": f"{c['detail'][0].upper()}{c['detail'][1:]}: {c['share']:.0%} of the time."})
    caveats = ["The cycles are exact for this hardware design in simulation. They are not a measurement of a chip: its clock, its memory and its build would differ.",
               f"Seconds in units, moves and spans assume {hz / 1e9:g} GHz, only to have a scale."]
    caveats += d.get("NOTES", [])
    for name in got["slots"]:
        members = [u for u in a.issuers if u["slot"] == name]
        having = sum(u["alive"] for u in members) / cycles
        if len(members) > 1 and having < 0.75 * len(members):
            caveats.append(f"On average only {having:.1f} of {len(members)} {s['kind']}s had work in {name}. With more of them busy, the wait of one would be filled by another.")
    unused = sorted(set(slots) - set(got["slots"]))
    if unused:
        caveats.append(f"Not started, so left out of the shares: {', '.join(unused)}.")
    if not note["done"]:
        caveats.insert(0, f"The program had not finished after {cycles:,} cycles, so this is only its beginning.")
    if note["wrong"]:
        caveats.insert(0, f"The design's result differs from the reference model: {note['wrong']}")
    if note["generated"]:
        caveats.append("The data in memory was made for this run, by the program's file or by the tool.")
    caveats.append(f"Every cycle is kept as recording {note['id']}: python3 explorer.py rtl open {note['id']}, or rtl rows and rtl signals for text.")
    return {"format": 1, "backend": "rtl", "target": {"name": d.get("TARGETS")[note["target"]]["name"], "detail": f"RTL {build.digest(d, note['target'])}, built with {build.version()}"},
            "subject": {"file": file, "function": note["function"], "digest": note["digest"]}, "workload": {"inputs": note["inputs"], "generated": note["generated"]},
            "metric": {"name": "run time", "unit": "cycles", "value": cycles, "low": cycles, "high": cycles, "samples": 1, "source": "simulated"},
            "limit": limit(a, got["slots"]), "causes": causes, "unexplained": unexplained, "units": units, "moves": moves, "spans": spans, "lines": lines, "advice": advice,
            "caveats": caveats, "answer": answer, "recording": note["id"]}


def waits_of(part) -> list:
    """A part's waits by cause, the longest first, each with the words of its largest reason."""
    out = {}
    for w in sorted(part.get("waits", ()), key=lambda w: -w["share"]):
        if w["share"]:
            c = out.setdefault(w["cause"], {"id": w["cause"], "share": 0, "detail": w["detail"]})
            c["share"] = round(min(1, c["share"] + w["share"]), 6)
    return sorted(out.values(), key=lambda c: -c["share"])


def by_cause(s, took, cycles) -> list:
    out = defaultdict(float)
    for (group, r, _), n in took.items():
        rule = rule_of(s, group, r)
        if rule:
            out[rule["cause"]] += n / cycles
    return [{"id": k, "share": round(min(1, v), 6)} for k, v in sorted(out.items(), key=lambda x: -x[1])]


def spans_of(a, s, hz) -> list:
    """What each issuing unit did when: runs of work and of one kind of wait. Of a long run, only the longest."""
    out = []
    for u in a.issuers:
        if not u["alive"]:
            continue
        raw = [(x[0], x[1], rule_of(s, x[2], x[3])) for x in u["segments"]] + [(n, n + 1, "work") for n, *_ in u["issues"]]
        last = None
        for lo, hi, rule in sorted(raw, key=lambda x: x[:2]):
            name, cause = ("working", None) if rule == "work" else (rule["detail"], rule["cause"]) if rule else ("unexplained", None)
            if last and last["name"] == name and last["_to"] == lo:
                last["_to"] = hi
            else:
                last = {"unit": u["unit"], "name": name, "_from": lo, "_to": hi, "cause": cause}
                out.append(last)
    out = sorted(sorted(out, key=lambda x: x["_from"] - x["_to"])[:SPANS], key=lambda x: (x["_from"], x["unit"]))
    return [{"unit": x["unit"], "name": x["name"], "start": x["_from"] / hz, "end": x["_to"] / hz, "cause": x["cause"], "source": "simulated"} for x in out]


def prove(slow, fixed, case) -> dict:
    """The fixed version's cycles over the slow one's. The same simulation always takes the same cycles, so one run of each is the whole answer.
    Refused when the two don't compute the same thing."""
    a, b = (run(p, case.get("function"), case.get("target"), threads=case.get("threads")) for p in (slow, fixed))
    for note in (a, b):
        if not note["done"] or note["wrong"]:
            raise build.Failed(f"{note['name']}: {note['wrong'] or 'it did not finish'}")
    if a["answer"] is None or a["answer"] != b["answer"]:
        raise build.Failed(f"{a['name']} and {b['name']} give different answers, or don't say which rows are the answer (.out).")
    ratio = b["cycles"] / a["cycles"]
    return {"ratio": ratio, "low": ratio, "high": ratio}


def compare(path, targets, function=None) -> list:
    """The same program on several designs, or versions of one: [{target, name, cycles, ratio, limit, causes, parts, build}], the first the one the others are
    held against. Refused when they don't compute the same thing."""
    out, first = [], None
    for t in targets:
        note = run(path, function, t)
        if not note["done"] or note["wrong"]:
            raise build.Failed(f"{note['target']}: {note['wrong'] or 'it did not finish'}")
        first = first or note
        if note["answer"] is None or note["answer"] != first["answer"]:
            raise build.Failed(f"{first['target']} and {note['target']} give different answers, or the design doesn't say which numbers are the answer (its `answer` function).")
        r = record_of(note)
        out.append({"target": note["target"], "name": r["target"]["name"], "id": note["id"], "cycles": note["cycles"], "ratio": note["cycles"] / first["cycles"], "limit": r["limit"],
                    "causes": {c["id"]: c["share"] for c in r["causes"]}, "unexplained": r["unexplained"], "busy": {u["id"]: u["busy"] for u in r["units"]}, "build": note["build"]})
    return out
