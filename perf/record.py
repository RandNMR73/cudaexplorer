"""Checks a performance record (perf/FORMAT.md). Standard library only.

    python3 perf/record.py FILE.json
"""
from __future__ import annotations

import json
import math
import sys

BACKENDS = ("cpu", "cuda", "tt")
SOURCES = ("measured", "sampled", "translated", "modelled", "simulated", "recorded")
CAUSES = ("compute", "scalar", "dependency", "l1_miss", "l2_miss", "memory", "tlb", "branch", "frontend", "divide", "store_order",
          "sync", "divergence", "occupancy", "transfer", "launch", "overhead")
FIELDS = {"format": int, "backend": str, "target": dict, "subject": dict, "workload": dict, "metric": dict, "limit": (dict, type(None)),
          "causes": list, "unexplained": (int, float), "lines": list, "advice": list, "caveats": list, "answer": str}


def problems(rec) -> list[str]:
    """What is wrong with a record, in words; an empty list when it is fine."""
    if not isinstance(rec, dict):
        return ["a record is a JSON object"]
    bad = [f"{k} is missing" for k in FIELDS if k not in rec]
    bad += [f"{k} has the wrong type" for k, t in FIELDS.items() if k in rec and (not isinstance(rec[k], t) or isinstance(rec[k], bool))]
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

    if rec["format"] != 1:
        bad.append("format must be 1")
    if rec["backend"] not in BACKENDS:
        bad.append(f"backend must be one of {', '.join(BACKENDS)}")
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
    for i, l in enumerate(rec["lines"]):
        if need(f"lines[{i}]", l, "file", "line", "share", "causes", "source"):
            num(f"lines[{i}].share", l["share"], 0, 1)
            source(f"lines[{i}]", l)
    for i, a in enumerate(rec["advice"]):
        if need(f"advice[{i}]", a, "cause", "try", "predicted", "why") and a["predicted"] is not None:
            if need(f"advice[{i}].predicted", a["predicted"], "low", "high"):
                num(f"advice[{i}].predicted.low", a["predicted"]["low"])
                num(f"advice[{i}].predicted.high", a["predicted"]["high"])
    if not rec["answer"].strip():
        bad.append("answer is empty")
    return bad


def main_cause(rec) -> str | None:
    """The costliest cause, or None when more is unexplained than explained by any one."""
    top = max(rec["causes"], key=lambda c: c["share"], default=None)
    return top["id"] if top and top["share"] > rec["unexplained"] else None


if __name__ == "__main__":
    found = problems(json.load(open(sys.argv[1], encoding="utf-8")))
    print("\n".join(found) or "ok")
    raise SystemExit(bool(found))
