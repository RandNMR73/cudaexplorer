"""Checks a performance record (perf/FORMAT.md). Standard library only.

    python3 perf/record.py FILE.json
"""
from __future__ import annotations

import json
import math
import re
import sys
from pathlib import Path

if str(Path(__file__).resolve().parent) not in sys.path:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
import parts as job_parts  # noqa: E402

SOURCES = ("measured", "sampled", "translated", "modelled", "simulated", "recorded")
CAUSES = ("compute", "scalar", "dependency", "l1_miss", "l2_miss", "memory", "tlb", "branch", "frontend", "divide", "store_order",
          "sync", "sharing", "imbalance", "divergence", "occupancy", "transfer", "launch", "overhead", "network", "storage", "system", "waiting")
FIELDS = {"format": int, "backend": str, "target": dict, "subject": dict, "workload": dict, "metric": dict, "limit": (dict, type(None)),
          "causes": list, "unexplained": (int, float), "units": list, "lines": list, "advice": list, "moves": list, "spans": list, "caveats": list, "answer": str}


OPTIONAL = {"timeline": dict, "stages": list, "operations": list, "overheads": list, "energy": dict, "memory": dict, "part": dict, "steps": list, "labels": list, "locks": dict, "failed": dict}
OURS = "this profiler"                          # in a cause's `parts`, the profiler's own time: never something a fix can save
NO_CORE = "ready, but no core was free"         # and time in which others had the cores
WATCHED = "while watched"                       # how a metric's name ends when the profiler's own time is in it
SEEN = ("seen", "estimated", "unseen")


def problems(rec) -> list[str]:
    """What is wrong with a record, in words; an empty list when it is fine."""
    if not isinstance(rec, dict):
        return ["a record is a JSON object"]
    bad = [f"{k} is missing" for k in FIELDS if k not in rec]
    bad += [f"{k} has the wrong type" for k, t in FIELDS.items() if k in rec and (not isinstance(rec[k], t) or isinstance(rec[k], bool))]
    bad += [f"{k} has the wrong type" for k, t in OPTIONAL.items() if k in rec and not isinstance(rec[k], t)]
    if bad:
        return bad

    def num(where, v, lo=0.0, hi=math.inf):
        if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) or not lo <= v <= hi:
            bad.append(f"{where} must be a number from {lo:g} to {hi:g}, not {v!r}")
            return 0.0
        return v

    def need(where, d, *keys):
        if not isinstance(d, dict):
            bad.append(f"{where} must be an object")
            return False
        gone = [k for k in keys if k not in d]
        bad.extend(f"{where}.{k} is missing" for k in gone)
        return not gone

    def source(where, d):
        if d.get("source") not in SOURCES:
            bad.append(f"{where}.source must be one of {', '.join(SOURCES)}")

    def parts(where, d):
        if not isinstance(d["causes"], list):
            bad.append(f"{where}.causes must be a list")
            return
        for c in d["causes"]:
            if need(f"{where}.causes", c, "id", "share"):
                num(f"{where}.causes.share", c["share"], 0, 1)
                if c["id"] not in CAUSES:
                    bad.append(f"{where}.causes: {c['id']!r} is unknown")

    if rec["format"] != 1:
        bad.append("format must be 1")
    if not re.fullmatch(r"[a-z][a-z0-9_]*", rec["backend"]):
        bad.append("backend must be its folder's name in perf/backends")
    need("target", rec["target"], "name", "detail")
    need("subject", rec["subject"], "file", "function", "digest")
    need("workload", rec["workload"], "inputs", "generated")
    m = rec["metric"]
    if need("metric", m, "name", "unit", "value", "low", "high", "samples", "source"):
        source("metric", m)
        lo, v, hi = (num(f"metric.{k}", m[k]) for k in ("low", "value", "high"))
        if not lo <= v <= hi:
            bad.append("metric needs low <= value <= high")
    if rec["limit"] is not None and need("limit", rec["limit"], "value", "unit", "reason", "source"):
        num("limit.value", rec["limit"]["value"])
        source("limit", rec["limit"])
    total, seen = num("unexplained", rec["unexplained"], 0, 1), set()
    for i, c in enumerate(rec["causes"]):
        w = f"causes[{i}]"
        if need(w, c, "id", "share", "source", "evidence"):
            total += num(f"{w}.share", c["share"], 0, 1)
            source(w, c)
            if c["id"] not in CAUSES or c["id"] in seen:
                bad.append(f"{w}.id {c['id']!r} is unknown or repeated")
            seen.add(c["id"])
            if not c["evidence"]:
                bad.append(f"{w} has no evidence")
    if abs(total - 1) > 0.005:
        bad.append(f"the causes and unexplained add up to {total:.3f}, not 1")
    ids = set()
    for i, u in enumerate(rec["units"]):
        w = f"units[{i}]"
        if need(w, u, "id", "kind", "parent", "busy", "share", "causes", "source"):
            num(f"{w}.busy", u["busy"], 0, 1)
            num(f"{w}.share", u["share"], 0, 1)
            source(w, u)
            parts(w, u)
            if u["id"] in ids or u["parent"] is not None and u["parent"] not in ids:
                bad.append(f"{w}: ids are unique and a parent comes before its children")
            ids.add(u["id"])
    for i, v in enumerate(rec["moves"]):
        w = f"moves[{i}]"
        if need(w, v, "from", "to", "bytes", "busy", "limit", "source"):
            source(w, v)
            num(f"{w}.bytes", v["bytes"])
            for k, top in (("busy", 1), ("limit", math.inf)):
                if v[k] is not None:
                    num(f"{w}.{k}", v[k], 0, top)
            if v["from"] not in ids or v["to"] not in ids:
                bad.append(f"{w}: from and to must be ids in units")
    for i, v in enumerate(rec["spans"]):
        w = f"spans[{i}]"
        if need(w, v, "unit", "name", "start", "end", "cause", "source"):
            source(w, v)
            if num(f"{w}.start", v["start"]) > num(f"{w}.end", v["end"]):
                bad.append(f"{w} ends before it starts")
            if v["unit"] not in ids:
                bad.append(f"{w}.unit must be an id in units")
            if v.get("by") is not None and v["by"] not in ids:
                bad.append(f"{w}.by must be an id in units")
            if v["cause"] is not None and v["cause"] not in CAUSES:
                bad.append(f"{w}.cause {v['cause']!r} is unknown")
    names, top = set(), 0.0
    for i, s in enumerate(rec.get("stages", [])):
        w = f"stages[{i}]"
        if need(w, s, "name", "parent", "share", "causes", "limit", "bytes", "saves", "source"):
            source(w, s)
            parts(w, s)
            share = num(f"{w}.share", s["share"], 0, 1)
            top += share if s["parent"] is None else 0
            if s["name"] in names or s["parent"] is not None and s["parent"] not in names:
                bad.append(f"{w}: names are unique and a parent comes before its children")
            names.add(s["name"])
            if s["bytes"] is not None:
                num(f"{w}.bytes", s["bytes"])
            if s["limit"] is not None and need(f"{w}.limit", s["limit"], "value", "unit", "reason", "source"):
                num(f"{w}.limit.value", s["limit"]["value"])
                source(f"{w}.limit", s["limit"])
            if s["saves"] is not None and need(f"{w}.saves", s["saves"], "low", "high", "source"):
                source(f"{w}.saves", s["saves"])
                if num(f"{w}.saves.low", s["saves"]["low"], 0, 1) > num(f"{w}.saves.high", s["saves"]["high"], 0, 1):
                    bad.append(f"{w}.saves needs low <= high")
    if top > 1.005:
        bad.append(f"the outermost stages add up to {top:.3f}, more than 1")
    for i, o in enumerate(rec.get("operations", [])):
        w = f"operations[{i}]"
        if need(w, o, "name", "unit", "with", "cause", "count", "failed", "seconds", "blocking", "bytes", "file", "line", "source"):
            source(w, o)
            if o["cause"] not in CAUSES:
                bad.append(f"{w}.cause {o['cause']!r} is unknown")
            if o["unit"] is not None and o["unit"] not in ids:
                bad.append(f"{w}.unit must be an id in units")
            if num(f"{w}.failed", o["failed"]) > num(f"{w}.count", o["count"], 1):
                bad.append(f"{w} failed more often than it ran")
            if o["blocking"] is not None:
                num(f"{w}.blocking", o["blocking"], 0, 1)
            if o["bytes"] is not None:
                num(f"{w}.bytes", o["bytes"])
            t = o["seconds"]
            if need(f"{w}.seconds", t, "total", "median", "p99", "longest"):
                num(f"{w}.seconds.total", t["total"])
                known = [num(f"{w}.seconds.{k}", t[k]) for k in ("median", "p99", "longest") if t[k] is not None]
                if known != sorted(known):
                    bad.append(f"{w}.seconds needs median <= p99 <= longest")
    e = rec.get("energy")
    if isinstance(e, dict) and need("energy", e, "joules", "fast", "wakeups", "source", "covers"):
        joules = num("energy.joules", e["joules"])
        if e["fast"] is not None:
            num("energy.fast", e["fast"], 0, joules * 1.001)
        num("energy.wakeups", e["wakeups"])
        source("energy", e)
    m = rec.get("memory")
    if isinstance(m, dict) and need("memory", m, "unit", "source", "physical", "allocated", "allocations", "notes"):
        source("memory", m)
        for k in ("allocated", "allocations", "physical"):
            num(f"memory.{k}", m[k])
        for k in ("peak", "end"):
            if k in m and need(f"memory.{k}", m[k], "footprint", "program", "error", "parts"):
                whole = num(f"memory.{k}.footprint", m[k]["footprint"])
                if abs(sum(x["bytes"] for x in m[k]["parts"]) - whole) > 1e-3 * whole + 100:
                    bad.append(f"memory.{k}.parts must add up to the footprint, with a part named unexplained for the rest")
    if isinstance(rec.get("failed"), dict) and need("failed", rec["failed"], "code", "said"):
        num("failed.code", rec["failed"]["code"], 1)
    for i, o in enumerate(rec.get("overheads", [])):
        w = f"overheads[{i}]"
        if need(w, o, "name", "seen", "count", "seconds", "blocking", "file", "line", "source", "why"):
            if o["seen"] not in SEEN:
                bad.append(f"{w}.seen must be one of {', '.join(SEEN)}")
            elif o["seen"] == "unseen":
                if not o["why"] or any(o[k] is not None for k in ("count", "seconds", "blocking")):
                    bad.append(f"{w} is unseen: it needs a reason in why, and no numbers")
            else:
                source(w, o)
            for k, top in (("count", math.inf), ("seconds", math.inf), ("blocking", 1)):
                if o[k] is not None:
                    num(f"{w}.{k}", o[k], 0, top)
    for i, u in enumerate(rec["units"]):
        if isinstance(u, dict) and "states" in u and need(f"units[{i}].states", u["states"], "running", "ready", "blocked", "source"):
            source(f"units[{i}].states", u["states"])
            for k in ("running", "ready", "blocked"):
                num(f"units[{i}].states.{k}", u["states"][k], 0, 1)
    for i, l in enumerate(rec["lines"]):
        if need(f"lines[{i}]", l, "file", "line", "share", "causes", "source"):
            num(f"lines[{i}].share", l["share"], 0, 1)
            parts(f"lines[{i}]", l)
            source(f"lines[{i}]", l)
            if "function" in l and (not isinstance(l["function"], str) or not l["function"]):
                bad.append(f"lines[{i}].function must be a name, or left out")
    for i, a in enumerate(rec["advice"]):
        if need(f"advice[{i}]", a, "cause", "try", "predicted", "why") and a["predicted"] is not None:
            if need(f"advice[{i}].predicted", a["predicted"], "low", "high"):
                num(f"advice[{i}].predicted.low", a["predicted"]["low"])
                num(f"advice[{i}].predicted.high", a["predicted"]["high"])
        if isinstance(a, dict) and a.get("at_most") is not None:
            num(f"advice[{i}].at_most", a["at_most"], 0, 1)
    bad += job_parts.problems(rec)
    for i, s in enumerate(rec.get("steps", [])):
        if isinstance(s, dict) and "source" in s:
            source(f"steps[{i}]", s)
    moments(rec, num, need, source, bad)
    if not rec["answer"].strip():
        bad.append("answer is empty")
    return bad


def moments(rec, num, need, source, bad):
    """`labels` and `locks` (perf/FORMAT.md, "Labels, slow moments and locks")."""
    def tally(where, t):
        if t is not None and not job_parts.is_tally(t):
            bad.append(f"{where} must be a tally (perf/parts.py) or null")
    seen = set()
    for i, l in enumerate(rec.get("labels", [])):
        w = f"labels[{i}]"
        if not need(w, l, "name", "kind", "from", "file", "line", "count", "time", "waits", "slow", "source"):
            continue
        source(w, l)
        num(f"{w}.count", l["count"])
        tally(f"{w}.time", l["time"])
        if l["kind"] not in ("region", "event", "value") or l["from"] not in ("program", "nvtx", "signpost", "record_function", "tracy", "function"):
            bad.append(f"{w}: kind is region, event or value, and from is program, nvtx, signpost, record_function, tracy or function")
        if (l["name"], l["kind"], l["from"]) in seen:
            bad.append(f"{w}: one entry for each name, kind and from")
        seen.add((l["name"], l["kind"], l["from"]))
        for j, x in enumerate(l["waits"]):
            if need(f"{w}.waits[{j}]", x, "cause", "item", "seconds", "source"):
                num(f"{w}.waits[{j}].seconds", x["seconds"])
                source(f"{w}.waits[{j}]", x)
        s = l["slow"]
        if s is not None and need(f"{w}.slow", s, "over", "count", "few", "groups", "examples"):
            num(f"{w}.slow.count", s["count"], 1, max(1, l["count"]))
            if s["few"] and s["groups"]:
                bad.append(f"{w}.slow has too few calls to say why, so it can't have groups")
            for j, g in enumerate(s["groups"]):
                if need(f"{w}.slow.groups[{j}]", g, "count", "reason", "cause", "seconds", "file", "line", "by"):
                    num(f"{w}.slow.groups[{j}].count", g["count"], 1)
                    if g["cause"] is not None and g["cause"] not in CAUSES:
                        bad.append(f"{w}.slow.groups[{j}].cause {g['cause']!r} is unknown")
            for j, e in enumerate(s["examples"]):
                if need(f"{w}.slow.examples[{j}]", e, "start", "end", "number", "unit") and num(f"{w}.slow.examples[{j}].start", e["start"]) > num(f"{w}.slow.examples[{j}].end", e["end"]):
                    bad.append(f"{w}.slow.examples[{j}] ends before it starts")
    k = rec.get("locks")
    if isinstance(k, dict) and need("locks", k, "rows", "chains", "orders", "system"):
        for i, r in enumerate(k["rows"]):
            w = f"locks.rows[{i}]"
            if need(w, r, "name", "kind", "waited", "held", "busy", "taken_at", "held_by", "waiters", "handed_over", "holder_unseen", "over_time", "source"):
                source(w, r)
                tally(f"{w}.waited", r["waited"])
                tally(f"{w}.held", r["held"])
        for i, o in enumerate(k["orders"]):
            if need(f"locks.orders[{i}]", o, "locks", "threads", "steps", "said", "source") and len(o["locks"]) != len(o["steps"]):
                bad.append(f"locks.orders[{i}] needs one step for each lock")


def most(share, word="Most") -> str:
    """How to say the size of the largest part: "most" is only for a half or more."""
    return word if share >= 0.5 else {"Most": "The largest part", "most of it": "the largest part of it"}[word]


def main_cause(rec) -> str | None:
    """The costliest cause, or None when more is unexplained than explained by any one."""
    top = max(rec["causes"], key=lambda c: c["share"], default=None)
    return top["id"] if top and top["share"] > rec["unexplained"] else None


if __name__ == "__main__":
    found = problems(json.load(open(sys.argv[1], encoding="utf-8")))
    print("\n".join(found) or "ok")
    raise SystemExit(bool(found))
