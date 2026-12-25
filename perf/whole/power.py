"""What a whole program's energy went to: macOS keeps a count in nanojoules for every thread, and watch.c reads it at each sample. So a line's energy is
what the thread's count grew by while it was seen there. No price list is needed; the count itself is Apple's own model of the cores."""
from __future__ import annotations

import subprocess
import sys
from collections import Counter, defaultdict

import energy
import ioreport
from . import advice as A
from . import records as R

LEAST = 25                          # samples with energy a line needs before it gets a number: its error is then within about 40%
BUCKET = 0.05                       # seconds: power over time is an average over at least this much, about 25 samples of a thread
SHARED = (("all processor cores", "CPU Energy"), ("the main memory chips", "DRAM"), ("the graphics chip", "GPU Energy"))


def machine():
    """Reads this Mac's own energy counts for its large parts, or None when macOS doesn't give them."""
    try:
        return ioreport.Reader(("Energy Model",))
    except (ioreport.Unavailable, OSError, AttributeError):
        return None


def parts(a, b) -> list:
    """What the large parts of the whole Mac used between two readings. Other programs are in it, so it is no part of a program's total."""
    got = ioreport.since(a, b) if a and b else {}
    rows = [(name, next((v["joules"] for k, v in got.items() if k[2] == channel and "joules" in v), None)) for name, channel in SHARED]
    return [{"name": n, "joules": j, "kind": "estimate", "shared": True} for n, j in rows if j is not None]


def seen(p):
    """(time, seconds since the look before, joules, user's part, stack) for each look at a thread that had used energy."""
    for tid, rows in p.samples.items():
        for x, y in zip(rows, rows[1:]):
            if x.joules is None or y.joules is None or y.joules <= x.joules:
                continue
            u, k = max(0.0, y.user - x.user), max(0.0, y.system - x.system)
            yield y.t, y.t - x.t, y.joules - x.joules, u / (u + k) if u + k else 1.0, y.stack, tid


def grown(p, i, first) -> float:
    """How much one of the process's own counts, in nJ, grew in this program image. What came before our library is in it for the first image."""
    rows = [t for t in p.tasks if len(t) > i]
    return max(0.0, (rows[-1][i] - (0 if first else rows[0][i])) * 1e-9) if rows else 0.0


def split(run, work, at, window=False):
    """({process: joules it used itself}, {process: joules of ours}, rows): rows are (process, joules, cause, line or None)."""
    whole, ours, rows = {}, {}, []
    for p in run.all:
        used, mine = grown(p, 16, p is run.by_pid[p.pid][0] and not window), grown(p, 18, not window)      # a window's first counts are from its beginning
        for _, _, j, user, stack, _ in seen(p):
            cause, item = work.kind(p, stack)
            if item == A.OURS:
                mine += j
                continue
            line = at(p, stack)
            for part, c in ((user, cause), (1 - user, "system")):
                if part > 0:
                    rows.append((p, j * part, c, line))
        whole[p], ours[p] = max(0.0, used - mine), min(mine, used)
    return whole, ours, rows


def peak(run, scale):
    """The most watts over a stretch of BUCKET seconds, or None when the run is too short to have ten of them."""
    length = max(BUCKET, (run.end - run.start) / 400)
    if run.end - run.start < 10 * length:
        return None
    got = defaultdict(float)
    for p in run.all:
        for t, long, j, *_ in seen(p):              # a look can come late: spread it over the time it stands for
            a, left = t - long, j
            while a < t:
                i = int((a - run.start) // length)
                b = min(t, run.start + (i + 1) * length)
                if b <= a:                          # rounding at an edge
                    i, b = i + 1, min(t, run.start + (i + 2) * length)
                got[i] += left * (b - a) / long
                a = b
    return max(got.values(), default=0.0) / length * scale or None


def of(base, once, run, work, at, around=(), window=False) -> dict:
    """The record's `energy`, or {} when macOS counts none. `base` holds the counts of the run with nothing added, `around` the parts of the whole Mac during it."""
    if not base.get("energy_nj"):
        return {}
    alone = base["energy_nj"] * 1e-9
    whole, ours, rows = split(run, work, at, window)
    first = run.all[0]
    mine = [p for p in run.all if p.pid == first.pid]           # a program that becomes another one is still the process that was measured
    seen_whole, there = sum(whole[p] for p in mine), sum(ours[p] for p in mine) if once else 0.0
    if not seen_whole:
        return A.energy(base, once, len(run.by_pid) > 1)
    children = [p for p in run.all if p not in mine]
    scale = {p: (alone - min(there, alone)) / seen_whole if p in mine else 1.0 for p in run.all}
    total = alone + sum(whole[p] for p in children)
    causes, lines, looks, why = Counter(), Counter(), Counter(), defaultdict(Counter)
    for p in run.all:                               # more by samples than the process used can only be rounding or another count's lag
        got = sum(j for q, j, _, _ in rows if q is p)
        if got > whole[p]:
            scale[p] *= whole[p] / got
    names = {}
    for p, j, cause, line in rows:
        j *= scale[p]
        if cause:
            causes[cause] += j
        if line:
            lines[line[:2]] += j
            looks[line[:2]] += 1
            why[line[:2]][cause or "unexplained"] += j
            names.setdefault(line[:2], (line[2] or "").split("(")[0])
    if there:
        causes["overhead"] += min(there, alone)
    few = sum(1 for k in lines if looks[k] < LEAST and lines[k] > 0.02 * total)
    out = []
    for (f, n), j in lines.most_common(20):
        if looks[f, n] < LEAST:
            continue
        rough = 2 / looks[f, n] ** 0.5
        out.append({"file": f, "line": n, **({"function": names[f, n]} if names[f, n] else {}), "joules": j, "low": j * (1 - rough), "high": min(total, j * (1 + rough)), "kind": "estimate",
                    "causes": [{"id": i, "share": min(1.0, v / j)} for i, v in why[f, n].most_common(3) if i in A.CAUSES]})
    fast, ticks = base["p_energy_nj"] * 1e-9, (base["p_user"] + base["p_system"]) * R.TICK
    notes = []
    if few:
        notes.append(f"{few} line{'s' if few > 1 else ''} with more than 2% of the energy {'were' if few > 1 else 'was'} seen fewer than {LEAST} times, which is too seldom for a number: {'they are' if few > 1 else 'it is'} left out.")
    if around:
        cores = next((x["joules"] for x in around if x["name"] == SHARED[0][0]), 0)
        if cores:
            notes.append(f"In that time all programs together used {energy.amount(cores)} on the cores" + (f", so this one was about {min(1.0, alone / cores):.0%} of it" if alone <= 1.1 * cores else "")
                         + "".join(f"; {x['name']} used {energy.amount(x['joules'])}" for x in around[1:]) + ". macOS doesn't say how much of the last two was for this program." * (len(around) > 1))
    seconds = base["seconds"]
    top = peak(run, scale[first])
    if top is not None and top < total / seconds:               # the watched run was stretched, so its power isn't the plain run's
        top = None
    return {"energy": energy.of(
        total, seconds, "estimate", "measured",
        "macOS's own count for this program's threads on the processor cores, not the memory, the graphics chip, the screen or the disk, and without the idle power of the Mac"
        + (". The programs it started are in it, from the watched run" if children else "") + (". This profiler's own work is in it, under overhead" if once else ""),
        causes=[{"id": i, "joules": j, "kind": "estimate"} for i, j in causes.items() if j > 0], lines=out, peak=top,
        fast=fast if not children else None, wakeups=base["interrupt_wakeups"], parts=list(around) or None, notes=notes or None,
        clock={"hz": base["p_cycles"] / ticks, "most": None, "kind": "measured"} if ticks and base["p_cycles"] else None)}
