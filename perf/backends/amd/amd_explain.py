"""Turns a rocprofv3 recording into a record (perf/FORMAT.md).

What each number means is AMD's: a stall is cycles in which an instruction couldn't issue, idle is the gap before it. Where AMD's own
description leaves more than one reason open, the time stays unexplained here.
"""
from __future__ import annotations

import statistics
import sys
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
if str(ROOT / "amd") not in sys.path:
    sys.path.append(str(ROOT / "amd"))
import amdcore  # noqa: E402

from .amd_files import BadFile, kernels, short

GLOBAL, SCALAR, LOCAL, EITHER, STORES = "global memory", "scalar loads", "local memory", "scalar loads or local memory", "stores to finish"
QUICK = 100          # AMD: a wait below this many cycles a time is nearly always satisfied already, and its stall is waves competing to issue
TRY = {
    "memory": "Load less, or load it closer to its use: keep a tile in local memory, make neighbouring lanes read neighbouring addresses, and move loads up so that arithmetic runs before the wait.",
    "sync": "Cross fewer barriers, or give each work-item the same work between two of them.",
    "divide": "Replace divisions, square roots and the like: multiply by a reciprocal worked out once, or use a native_ version if its error is acceptable.",
    "dependency": "Give the compiler independent work to put between an instruction and the one that uses its result, for example by unrolling.",
    "frontend": "Make the loop's code smaller, with less unrolling or fewer branches, so it stays in the instruction cache.",
}


def waited(text, pending=()):
    """What a wait instruction waits for, by its counters and the loads that are outstanding."""
    op, _, args = text.replace("\t", " ").partition(" ")
    low, kinds = amdcore.lowers(op, args), set(pending)
    if any(c in low for c in ("vscnt", "storecnt")) and len(low) == 1:
        return STORES
    if any(c in low for c in ("vmcnt", "loadcnt", "samplecnt", "bvhcnt")):
        return GLOBAL
    if "kmcnt" in low or "lgkmcnt" in low and kinds and kinds <= {"smem"}:
        return SCALAR
    if "dscnt" in low or "lgkmcnt" in low and kinds and "smem" not in kinds:
        return LOCAL
    return EITHER if "lgkmcnt" in low else None


def unit(text):
    """(cause, the hardware's word) for an instruction whose unit was busy."""
    kind = amdcore.kind(text.split()[0] if text.split() else "")
    return {"vmem": ("memory", GLOBAL), "atomic": ("memory", GLOBAL), "scratch": ("memory", "scratch memory"), "lds": ("memory", LOCAL), "smem": ("memory", SCALAR),
            "trans": ("divide", "long vector instructions"), "sync": ("sync", "barrier")}.get(kind, ("compute", "matrix units" if kind == "matrix" else "scalar unit" if kind == "salu" else "vector units"))


def of_sample(r):
    """(cause, detail) for one PC sample, or None when the file doesn't say."""
    text, reason, kind = r["text"], r["reason"], amdcore.kind(r["text"].split()[0] if r["text"].split() else "")
    if r["issued"]:
        return "compute", "issuing"
    if reason is None or reason == "WAITCNT":            # host-trap samples have no reason: only an instruction that is a wait tells
        what = waited(text) if kind == "wait" else None
        if kind == "sync" and reason is None:
            return "sync", "barrier"
        return ("memory", what or "an earlier access") if what or reason else None
    if reason in ("ARBITER_NOT_WIN", "ARBITER_WIN_EX_STALL"):
        return unit(text)
    return {"ALU_DEPENDENCY": ("dependency", "an earlier result"), "INTERNAL_INSTRUCTION": ("dependency", "gaps the compiler put in"), "NO_INSTRUCTION_AVAILABLE": ("frontend", "instruction fetch"),
            "BARRIER_WAIT": ("sync", "barrier")}.get(reason)


def of_trace(rows):
    """[(row, cause or None, detail, cycles)] for a thread trace. The parts of a row add up to its latency and idle."""
    ops = [r["text"].split()[0] if r["text"].split() else "" for r in rows]
    chip = "gfx1201" if any(o.startswith("s_wait_") for o in ops) else "gfx1100" if any("vscnt" in o or o.startswith("s_delay_alu") for o in ops) else "gfx942"
    listed = [{"text": r["text"].replace(" ", "\t", 1), "op": o, "kind": amdcore.kind(o)} for r, o in zip(rows, ops)]
    amdcore.waits(listed, chip)
    out = []
    for r, x in zip(rows, listed):
        work = r["latency"] - r["stall"]
        if x["kind"] == "sync":
            out.append((r, "sync", "barrier", r["latency"]))
        elif x["kind"] == "wait":
            what = waited(r["text"], {listed[i]["kind"] for i in x.get("waits", ())})
            quick = what and r["hits"] and r["latency"] < QUICK * r["hits"]
            out.append((r, None if quick or not what else "memory", "quick waits" if quick else what or "", r["latency"]))
        else:
            out.append((r, "compute", "executing", work))
            out.append((r, *unit(r["text"]), r["stall"]))
        end = r["text"].startswith("s_endpgm")
        out.append((r, "memory" if end else None, STORES if end else "gaps", r["idle"]))
    return [x for x in out if x[3]]


def shares(parts, source, word):
    """The record's causes and unexplained share, from [(row, cause, detail, weight)]."""
    total = sum(p[3] for p in parts)
    by, why = Counter(), defaultdict(Counter)
    for _, cause, detail, n in parts:
        by[cause] += n
        why[cause][detail] += n
    causes = [{"id": c, "share": n / total, "source": source, "detail": why[c].most_common(1)[0][0],
               "evidence": f"{n:,} of {total:,} {word}: " + ", ".join(f"{d} {m / total:.0%}" for d, m in why[c].most_common(4)) + "."} for c, n in by.most_common() if c]
    return causes, max(0.0, 1 - sum(c["share"] for c in causes)), why[None]


def by_line(parts, source):
    total, lines = sum(p[3] for p in parts), defaultdict(Counter)
    for r, cause, _, n in parts:
        if r["at"]:
            lines[r["at"]][cause] += n
    out = [{"file": f, "line": n, "share": sum(c.values()) / total, "source": source, "causes": [{"id": k, "share": v / sum(c.values())} for k, v in c.most_common() if k]} for (f, n), c in lines.items()]
    return sorted(out, key=lambda x: -x["share"])[:60]


def record(data, function=None, target=None) -> dict:
    there = kernels(data)
    fits = [k for k in there if not function or function in (k, short(k))]
    if not fits:
        raise BadFile(f"There is no kernel called {function} in {data['path'].name}. There is: {', '.join(there)}.")
    name = max(fits, key=lambda k: there[k])
    caveats = ["This was recorded earlier, on the machine that ran rocprofv3. Nothing was run now."]
    if len(there) > 1:
        caveats.append(f"The file has {len(there)} kernels. This is {'the one asked for' if function else 'the one with the most time'}; name another after a colon.")
    rec = {"format": 1, "backend": "amd", "target": {"name": "AMD GPU" + (f" ({target})" if target else ""), "detail": "The recording doesn't name the chip."},
           "subject": {"file": data["path"].name, "function": name, "digest": data["digest"]}, "workload": {"inputs": {}, "generated": False}, "limit": None,
           "units": [], "moves": [], "spans": [], "advice": [], "lines": [], "causes": [], "unexplained": 1.0, "caveats": caveats}
    return {"trace": from_trace, "samples": from_samples, "dispatches": from_dispatches}[data["what"]](rec, data, name)


def metric(name, unit_, values):
    return {"name": name, "unit": unit_, "value": statistics.median(values), "low": min(values), "high": max(values), "samples": len(values), "source": "recorded"}


def finish(rec, vgprs=None):
    known = [c for c in rec["causes"] if c["id"] != "compute"]
    for c in known[:3]:
        if c["id"] in TRY and c["share"] >= 0.05:
            rec["advice"].append({"cause": c["id"], "try": TRY[c["id"]], "predicted": None, "why": c["evidence"]})
    top = max(rec["causes"], key=lambda c: c["share"], default=None)
    if top is None or rec["unexplained"] > top["share"]:
        rec["answer"] = f"The recording can't say why {rec['subject']['function']} takes the time it does: {rec['unexplained']:.0%} of it is unexplained" + (f", more than the {top['share']:.0%} of the largest cause." if top else ".")
    elif top["id"] == "compute":
        rec["answer"] = f"{rec['subject']['function']} {'is mostly working' if top['share'] >= 0.5 else 'does more useful work than any one kind of waiting'}: {top['share']:.0%} of its waves' time went to issuing instructions or to units that were busy with them."
    else:
        rec["answer"] = f"{rec['subject']['function']}'s waves lose the most time to {top['detail']}: {top['share']:.0%}."
    if vgprs and vgprs > 64 and any(c["id"] == "memory" and c["share"] > 0.3 for c in rec["causes"]):
        rec["caveats"].append(f"It uses {vgprs} vector registers. Fewer may let more waves share a SIMD and hide the waiting: python3 explorer.py amd FILE shows where the steps are.")
    if any(c["id"] == "memory" for c in rec["causes"]):
        rec["caveats"].append("The recording says a wave waited for memory, not which cache or DRAM answered.")
    return rec


def from_trace(rec, data, name):
    rows = [r for r in data["rows"] if (r["kernel"] or "the traced kernel") == name]
    parts = of_trace(rows)
    rec["causes"], rec["unexplained"], left = shares(parts, "recorded", "wave cycles")
    rec["lines"] = by_line(parts, "recorded")
    rec["metric"] = metric("time of the traced waves, added up", "cycles", [sum(p[3] for p in parts)])
    if left["quick waits"]:
        rec["caveats"].append(f"Waits of under {QUICK} cycles a time are left unexplained. AMD says those are nearly always waves competing to issue, and not memory.")
    if left["gaps"]:
        rec["caveats"].append("Gaps between instructions are left unexplained: a dependency, another wave's turn and an instruction cache miss look the same.")
    rec["caveats"].append("A thread trace follows a few compute units, so other parts of the GPU may have done something else.")
    if data["waves"]:
        waves(rec, data["waves"])
    return finish(rec)


def waves(rec, all_):
    first, last = min(w["start"] for w in all_), max(w["end"] for w in all_)
    simds = defaultdict(list)
    for w in all_:
        simds[(w["se"], w["simd"])].append(w)
    work = sum(w["issued"] for w in all_) or 1
    for (se, sm), ws in sorted(simds.items()):
        spans, busy, end = sorted((w["start"], w["end"]) for w in ws), 0, first
        for a, b in spans:                               # the time in which at least one wave was there
            busy += max(0, b - max(a, end))
            end = max(end, b)
        rec["units"].append({"id": f"se{se}.simd{sm}", "kind": "SIMD", "parent": None, "busy": busy / max(1, last - first), "share": sum(w["issued"] for w in ws) / work, "causes": [], "source": "recorded"})
    rec["caveats"].append(f"{len(all_)} waves were traced on {len(simds)} SIMDs, over {last - first:,} cycles.")


def from_samples(rec, data, name):
    ids = {d["id"] for d in data["dispatches"] if d["kernel"] == name}
    rows = [r for r in data["rows"] if not data["dispatches"] or r["dispatch"] in ids or name == "every sampled kernel" and r["dispatch"] not in {d["id"] for d in data["dispatches"]}]
    parts = [(r, *(of_sample(r) or (None, "no reason given")), 1) for r in rows]
    rec["causes"], rec["unexplained"], _ = shares(parts, "recorded", "samples")
    rec["lines"] = by_line(parts, "recorded")
    times = [(d["end"] - d["start"]) / 1e9 for d in data["dispatches"] if d["id"] in ids]
    rec["metric"] = metric("time of one dispatch", "s", times) if times else metric("samples of its waves", "samples", [len(rows)])
    if not times:
        rec["caveats"].append("There is no kernel_trace.csv beside the samples, so nothing says how long the kernel took or which dispatch was which kernel.")
    if len(rows) < 400:
        rec["caveats"].append(f"{len(rows)} samples are few: a share can be wrong by {100 / len(rows) ** .5:.0f} points.")
    if not data["reasons"]:
        rec["caveats"].append("Host-trap samples say where a wave was and not why, so only samples on a wait or a barrier have a cause.")
    else:
        rec["caveats"].append(f"The compute units that were sampled held {statistics.mean(r['waves'] for r in rows):.1f} waves on average, over their four SIMDs.")
    if data["reasons"] and statistics.mean(r["lanes"] for r in rows) < 0.75 * max(r["lanes"] for r in rows):
        rec["caveats"].append(f"On average {statistics.mean(r['lanes'] for r in rows):.0f} lanes of a wave were on. Lanes that are off do no work, for example after a branch they disagreed on.")
    return finish(rec, next((d["vgprs"] for d in data["dispatches"] if d["id"] in ids), None))


def from_dispatches(rec, data, name):
    mine = [d for d in data["dispatches"] if d["kernel"] == name]
    rec["metric"] = metric("time of one dispatch", "s", [(d["end"] - d["start"]) / 1e9 for d in mine])
    first, last, busy, end = min(d["start"] for d in data["dispatches"]), max(d["end"] for d in data["dispatches"]), 0, 0
    for d in sorted(data["dispatches"], key=lambda d: d["start"]):
        busy, end = busy + max(0, d["end"] - max(d["start"], end)), max(end, d["end"])
    rec["units"] = [{"id": "gpu", "kind": "GPU", "parent": None, "busy": busy / max(1, last - first), "share": 1.0, "causes": [], "source": "recorded"}]
    rec["spans"] = [{"unit": "gpu", "name": d["kernel"], "start": (d["start"] - first) / 1e9, "end": (d["end"] - first) / 1e9, "cause": None, "source": "recorded"}
                    for d in sorted(data["dispatches"], key=lambda d: (d["start"], -d["end"]))[:500]]
    rec["caveats"].append("These are only the times of the dispatches. For the reasons, record PC samples or a thread trace.")
    return finish(rec, mine[0]["vgprs"])
