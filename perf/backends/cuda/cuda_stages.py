"""The stages of a kernel marked with __mark__("name"); lines: what each SM and warp was in, and when.

ktime gives each warp's arrival at each mark. This turns those into the timeline the trace backend reads, and that backend works out the shares, the waits and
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
    "ticks": "SELECT name, warp, fire, t FROM mark_ticks WHERE kind='mark' AND t IS NOT NULL ORDER BY warp, t",
    "warps": "SELECT warp, sm, t_entry, t_exit FROM warps",
    "waits": "SELECT s.warp, s.t, s.wait FROM stamps s JOIN points p ON p.id = s.point WHERE p.classes LIKE '%barrier%' AND s.wait > 0",
    "marks": "SELECT name, kind, row, point, status FROM marks"}
BEFORE = "before the first mark"


def timeline(name, ticks, warps, waits, mhz, launched) -> Trace:
    """A stage lasts from its mark to the warp's next one, or to its exit. Times are cycles on ktime's axis."""
    second = mhz * 1e6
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
    return Trace("ktime", name, workers, spans, complete=len(warps) >= launched)


def explain(trace) -> list[dict]:
    """The record's `stages`."""
    segs = trace_stages.segments(trace)
    rows = trace_stages.stages(trace, segs, trace_stages.per_place(trace, segs))
    for r in rows:
        r.pop("path", None)
        r["source"] = "measured"
    return rows
