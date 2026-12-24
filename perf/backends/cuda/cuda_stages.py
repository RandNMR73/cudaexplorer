"""The stages of a kernel marked with __mark__("name"); lines: what each SM and warp was in, and when.

ktime's "probe" capture gives a warp of each block's arrival at each mark, on every pass of a loop. (Its default capture keeps only a loop's last pass, which
puts nearly all the time in the wrong stage.) This turns those into the timeline the trace backend reads, and that backend works out the shares, the waits and
what a faster stage would save, so a saved timeline and a live one are explained by the same code.
"""
from __future__ import annotations

import sys
from pathlib import Path

TRACE = Path(__file__).resolve().parent.parent / "trace"
if str(TRACE) not in sys.path:
    sys.path.append(str(TRACE))
import trace_stages  # noqa: E402
from trace_read import WAIT, WORK, Trace  # noqa: E402

QUERIES = {
    "ticks": "SELECT name, warp, fire, at, t FROM mark_ticks WHERE kind='mark' ORDER BY warp, at",
    "warps": "SELECT warp, sm, t_entry, t_exit, cy FROM warps",
    "waits": "SELECT s.warp, s.t, s.c1, s.wait FROM stamps s JOIN points p ON p.id = s.point WHERE p.kind = 'bar' AND s.wait > 0"}
PAGE = 2000
BEFORE = "before the first mark"


def capture(job, gpu, table) -> dict:
    """The marks of one launch. `table` turns a reply's text into rows of numbers."""
    got = job.call("ktime", gpu_type=gpu, capture_mode="probe")
    out = {"overhead": got["summary"]["key_metrics"].get("overhead_ratio") if "key_metrics" in got["summary"] else None}
    for name, sql in QUERIES.items():
        rows = []
        while True:
            page = table(job.studio.call("ktime_query", run_id=got["run_id"], sql=f"{sql} LIMIT {PAGE} OFFSET {len(rows)}", limit=PAGE)["text"])
            rows += page
            if len(page) < PAGE:
                break
        out[name] = rows
    return out


def timeline(name, ticks, warps, waits, mhz, launched) -> Trace:       # launched: how many blocks ran, each with a warp here when the capture is whole
    """A stage lasts from its mark to the warp's next one, or to its exit. Times are cycles on ktime's axis."""
    second = mhz * 1e6
    known = lambda v: isinstance(v, (int, float))
    aligned = all(known(w["t_entry"]) and known(w["t_exit"]) for w in warps) and all(known(r["t"]) for r in ticks)
    if not aligned:         # the SMs' clocks could not be fitted to each other: every warp starts at 0, on its own clock
        warps = [{**w, "t_entry": 0, "t_exit": w["cy"]} for w in warps if known(w.get("cy"))]
        ticks = [{**r, "t": r["at"]} for r in ticks if known(r.get("at"))]
        waits = [{**r, "t": r["c1"]} for r in waits if known(r.get("c1"))]
    at, held = {}, {}
    for r in ticks:
        at.setdefault(r["warp"], []).append((r["t"], r["name"]))
    for r in waits:
        held.setdefault(r["warp"], []).append((r["t"] - r["wait"], r["t"]))
    spans, workers = [], {}
    for w in warps:
        who = f"warp {int(w['warp'])}"
        workers[who] = f"SM {int(w['sm'])}"
        marks = sorted(at.get(w["warp"], []))
        marks = [(w["t_entry"], BEFORE), *marks, (w["t_exit"], None)]
        for (a, stage), (b, _) in zip(marks, marks[1:]):
            if b <= a:
                continue
            spans.append((who, stage, a / second, b / second, WORK))
            for lo, hi in held.get(w["warp"], []):
                lo, hi = max(lo, a), min(hi, b)
                if hi > lo:
                    spans.append((who, stage, lo / second, hi / second, WAIT))
    return Trace("ktime", name, workers, spans, aligned=aligned, complete=len(warps) >= launched)


def explain(trace) -> list[dict]:
    """The record's `stages`."""
    segs = trace_stages.segments(trace)
    rows = trace_stages.stages(trace, segs, trace_stages.per_place(trace, segs))
    for r in rows:
        r.pop("path", None)
        r["source"] = "measured"
    return rows


def shown(trace, have) -> tuple[dict, list[str]]:
    """The timeline for the record: a span for each warp's stages and waits, and the units they belong to that aren't in `have`."""
    spans, said = trace_stages.kept_spans(trace, "measured")
    segs = trace_stages.segments(trace)
    lone = {w: sum(b - a for a, b, _, s in ss if s == WORK) for w, ss in segs.items()}
    each, everyone = {}, sum(lone.values()) or 1.0
    for w, v in lone.items():
        each[trace.workers[w]] = each.get(trace.workers[w], 0.0) + v

    def unit(name, kind, parent, v):
        return {"id": name, "kind": kind, "parent": parent, "busy": min(1.0, v / trace.length), "share": v / everyone, "causes": [], "source": "measured"}
    return {"units": [unit(p, trace.place, None, v) for p, v in each.items() if p not in have] + [unit(w, trace.kind, trace.workers[w], v) for w, v in lone.items()],
            "spans": spans}, said


def unfinished(warps) -> float:
    """The part of the launch for which the average SM had nothing left to run."""
    last = {}
    for w in warps:
        last[w["sm"]] = max(last.get(w["sm"], 0), w["t_exit"])
    end = max(last.values(), default=0)
    return sum(1 - t / end for t in last.values()) / len(last) if end else 0.0
