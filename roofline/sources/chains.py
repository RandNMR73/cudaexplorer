"""Two least times a roofline doesn't have, for one call of a C function: its chains of dependent work, and its whole-number arithmetic.

A turn of a loop that needs the turn before can't start sooner, however many units are free.
  turns     counted, by the counting build (cpu.py)
  a turn    modelled: the longest chain from one turn to the next (cpu/cycles.py), with latencies measured on this chip and every load a first-cache hit
  overlap   the core may start what comes after a loop while its last turns still wait, so the turns that fit in its window are left out each time a loop ends

What isn't certain is left out: a value handed from a store to a load, and a chain in the code around the loops. Where loops without branches inside hold less than
most of the executed instructions, no number is given: a small one would look like an answer.
"""
from __future__ import annotations

import math

import arm64
import core
import cycles

MOST = 0.9                          # of the executed instructions must be in loops that can be followed


def least(built, every, counts, instructions, outside, whole_number) -> dict:
    """{"latency": {"cycles", "turns", "loops"} or {"why"}, "whole": {"cycles", "count"} or None}. `counts`: how often each block of `every` ran in one call."""
    c = cycles.costs()
    if not c:
        return {"latency": {"why": f"Nobody has measured the latencies of {core.machine()['cpu']} yet."}, "whole": None}
    m, rows, plain = cycles.machine(c), built["rows"], 0
    for k, (a, b) in enumerate(every):
        ops = [arm64.decode(r["text"]) for r in rows[a:b] if "text" in r] if counts.get(k) else []
        plain += counts.get(k, 0) * sum(whole_number(op) and not (i + 1 < len(ops) and cycles.fused(ops[i + 1], op)) for i, op in enumerate(ops))
    whole = {"count": plain, "cycles": plain / c["ports"]["int"], "from": f"{c['ports']['int']:.2f} a cycle, measured ({c['file']})"} if plain else None
    return {"latency": _chains(built, every, counts, instructions, outside, c, m), "whole": whole}


def _chains(built, every, counts, instructions, outside, c, m):
    if outside:
        return {"why": f"It calls {', '.join(sorted(outside)[:3])}, and what waits for what in there isn't known."}
    rows, first, last = built["rows"], {a: k for k, (a, _) in enumerate(every)}, {b: k for k, (_, b) in enumerate(every)}
    found, inside = [], 0
    for x in (x for x in built["loops"] if x["inner"]):
        k = last.get(x["end"] + 1)
        body = [i for i in range(x["start"], x["end"] + 1) if "text" in rows[i]]
        if k is None or not counts.get(k) or every[k][0] > body[0]:     # more than one block: which way it went differs by turn
            continue
        entries = counts.get(first.get(x["end"] + 1), 0)
        if not entries:                                     # what comes after it never ran, so how often it ended isn't known
            continue
        ops, turns = [arm64.decode(rows[i]["text"]) for i in body], counts[k]
        inside += turns * len(ops)
        chain = cycles.settled(cycles.schedule(ops, m, min(64, max(8, 9000 // len(ops))), only_data=True, hand_over=False), len(ops))
        sure = max(0, turns - entries * math.ceil(m["window"] / len(ops)))
        if chain >= 0.02 and sure:
            found.append({"line": min(x["lines"] or [None]), "turns": sure, "all_turns": turns, "chain": round(chain, 3), "cycles": sure * chain})
    if inside < MOST * instructions:
        return {"why": f"Only {inside / max(1, instructions):.0%} of the instructions it runs are in loops without branches inside, and what waits for what is followed only there."}
    return {"cycles": sum(x["cycles"] for x in found), "turns": sum(x["turns"] for x in found), "loops": sorted(found, key=lambda x: -x["cycles"]),
            "from": f"latencies measured on {c['chip']} ({c['file']}), every load a first-cache hit, and a window of {m['window']} instructions, which is assumed"}
