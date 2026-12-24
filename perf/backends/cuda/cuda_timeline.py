"""Accounts for a whole program's time from what cuda_watch.cpp wrote: when the GPU ran kernels, copied, or stood idle, and which line asked for it.

Pure, with the standard library only: it runs beside the program, so that a long run comes back as a short summary.
"""
from __future__ import annotations

from collections import defaultdict

KINDS = {"1": "host to device", "2": "device to host", "8": "device to device", "10": "peer to peer", "fill": "fill"}
MOST = 400


def read(text) -> dict:
    out = {"kernels": [], "copies": [], "calls": [], "own": [], "python": {}, "native": {}, "begin": None, "end": None, "notes": []}
    for row in text.splitlines():
        f = row.split("\t")
        try:
            if f[0] == "K":
                out["kernels"].append((int(f[1]), int(f[2]), int(f[3]), f[4], f[5], f[6]))
            elif f[0] == "C":
                out["copies"].append((int(f[1]), int(f[2]), int(f[3]), KINDS.get(f[4], "other"), int(f[5])))
            elif f[0] == "D":
                out["calls"].append((int(f[1]), int(f[2]), int(f[3]), int(f[4]), f[5]))
            elif f[0] == "W":
                out["own"].append((int(f[1]), int(f[2])))
            elif f[0] == "P":
                out["python"][int(f[1])] = (f[2], int(f[3]), f[4])
            elif f[0] == "N":
                out["native"][int(f[1])] = tuple(f[2:])
            elif f[0] == "I":
                out["begin"] = int(f[1])
            elif f[0] == "E":
                out["end"] = int(f[1])
            elif f[0] == "X":
                out["notes"].append(f[1])
        except (ValueError, IndexError):
            continue        # the last row of a process that was killed
    return out


def blocks(grid) -> int:
    n = 1
    for x in grid.split("x"):
        n *= int(x)
    return n


def summary(seen, sms, line_of=lambda addresses, kernel: None) -> dict:
    """Seconds in each state between CUDA's start and the program's end, and who asked for them.

    At each moment the GPU counts as running kernels if any runs, else as copying, else as idle. An idle moment is `launch` while the program is
    inside a CUDA call: starting something, or waiting for work that hasn't begun or has just ended. It is `host` otherwise, and `own` while the
    watcher held the program up. Idle time belongs to the next thing the GPU was given."""
    begin, end = seen["begin"], seen["end"]
    known = {}

    def where(corr, kernel=""):
        if corr not in known:
            p, n = seen["python"].get(corr), seen["native"].get(corr)
            known[corr] = p or (line_of(n, kernel) if n else None)
        return known[corr]
    edges = []
    for i, k in enumerate(seen["kernels"]):
        edges += [(k[0], 1, "kernel", i), (k[1], -1, "kernel", i)]
    for i, c in enumerate(seen["copies"]):
        edges += [(c[0], 1, "copy", i), (c[1], -1, "copy", i)]
    for i, d in enumerate(seen["calls"]):
        edges += [(d[0], 1, "call", i), (d[1], -1, "call", i)]
    for i, w in enumerate(seen["own"]):
        edges += [(w[0], 1, "own", i), (w[1], -1, "own", i)]
    edges.sort(key=lambda e: (e[0], e[1]))
    live = {"kernel": set(), "copy": set(), "call": set(), "own": set()}
    total, ops, idle, inside = defaultdict(float), {}, [], defaultdict(float)
    now, spans, few = begin, [], 0.0

    def op(kind, i):
        if kind == "kernel":
            _, _, corr, grid, block, name = seen["kernels"][i]
            key = ("kernel", name, grid, block, where(corr, name))
        else:
            _, _, corr, name, _ = seen["copies"][i]
            key = ("copy", name, "", "", where(corr))
        return ops.setdefault(key, {"seconds": 0.0, "count": 0, "bytes": 0, "launch": 0.0, "host": 0.0})
    waiting = {"launch": 0.0, "host": 0.0}
    for t, way, kind, i in edges + [(end, 0, "end", 0)]:
        lo, hi = max(now, begin), min(t, end)
        if hi > lo:
            dt = (hi - lo) * 1e-9
            if live["kernel"]:
                total["kernel"] += dt
                for j in live["kernel"]:
                    op("kernel", j)["seconds"] += dt / len(live["kernel"])
                n = sum(blocks(seen["kernels"][j][3]) for j in live["kernel"])
                few += dt * max(0.0, 1 - n / sms)
            elif live["copy"]:
                total["copy"] += dt
                for j in live["copy"]:
                    op("copy", j)["seconds"] += dt / len(live["copy"])
            elif live["own"]:
                total["own"] += dt
            else:
                state = "launch" if live["call"] else "host"
                total[state] += dt
                waiting[state] += dt
                if live["call"]:
                    for j in live["call"]:
                        inside[seen["calls"][j][4]] += dt / len(live["call"])
        now = max(now, t)
        if way == 1:
            if kind in ("kernel", "copy"):
                o = op(kind, i)
                o["count"] += 1
                o["bytes"] += seen["copies"][i][4] if kind == "copy" else 0
                for s in waiting:
                    o[s] += waiting[s]
                    waiting[s] = 0.0
            live[kind].add(i)
        elif way == -1:
            live[kind].discard(i)
    for kind, rows in (("kernel", seen["kernels"]), ("copy", seen["copies"])):
        spans += [(r[1] - r[0], kind, r[5] if kind == "kernel" else r[3], (r[0] - begin) * 1e-9, (r[1] - begin) * 1e-9) for r in rows if r[0] >= begin and r[1] <= end]
    spans.sort(reverse=True)
    rows = [{"kind": k[0], "name": k[1], "grid": k[2], "block": k[3], "where": k[4], **v} for k, v in ops.items()]
    rows.sort(key=lambda r: -(r["seconds"] + r["launch"] + r["host"]))
    first = min((r[0] for r in seen["kernels"] + seen["copies"]), default=None)
    return {"seconds": (end - begin) * 1e-9, "states": dict(total), "few": few, "tail": waiting, "ops": rows[:MOST], "dropped_ops": max(0, len(rows) - MOST),
            "kernels": len(seen["kernels"]), "driver_calls": len(seen["calls"]), "looked_up": len(seen["own"]), "copies": len(seen["copies"]), "before_first": None if first is None else (first - begin) * 1e-9,
            "calls": dict(sorted(inside.items(), key=lambda kv: -kv[1])[:8]), "notes": seen["notes"], "spans": [s[1:] for s in spans[:MOST]]}
