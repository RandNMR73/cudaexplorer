"""Puts the parts of a job on one clock, and says how far off that can be.

Nobody can leave an all-reduce before the last rank came to it. So for two clocks A and B, every such exchange gives a hard range for how far B is ahead of A:

    (last arrival on B) - (first exit on A)   <=   B - A   <=   (first exit on B) - (last arrival on A)

The offset and its drift are fitted to the exits, which happen at nearly the same moment. The error that is shown is the distance from the fit to the edges of that range, over all
exchanges: a bound, not a spread. `scatter` is the spread of the exits around the fit: likely nearer the true error, but nothing is decided by it. A barrier or a very small
all-reduce in every step makes the bound itself small. Two moments closer than the error are never put in order.
"""
from __future__ import annotations

import statistics
from collections import defaultdict, deque

TOGETHER = {"all_reduce", "all_gather", "all_to_all", "reduce_scatter", "barrier"}          # everyone waits for the last one in these
ANCHORS = 256                   # exchanges used for each clock


def clock_id(part) -> str:
    """Processes of one host that read the same clock share it. A device's own clock is alone."""
    p = part["part"]
    kind = p["clock"]["kind"]
    if kind in ("unix", "monotonic") and p["host"]:
        return f"{p['host']} {kind}"
    return f"rank {p['rank']}"


def thin(keys) -> set:
    """At most ANCHORS of the keys, chosen by the keys alone, so that every part chooses the same."""
    m = 1
    while len(keys) > ANCHORS:
        m *= 2
        keys = [k for k in keys if (k[2] * 7 + k[3]) % m == 0]
    return set(keys)


def fit(a, b, sent=()) -> dict:
    """How far clock b is ahead of clock a, from {key: (last arrival, first exit, mean exit)} of each. `sent` has what sends say, as (when, least, most): nothing arrives before
    it was sent. Without any exchange of all, the middle of what the sends allow is taken."""
    keys = sorted(a.keys() & b.keys(), key=lambda k: a[k][1])
    if not keys:
        low, high = max((x[1] for x in sent if x[1] is not None), default=None), min((x[2] for x in sent if x[2] is not None), default=None)
        if low is None or high is None:
            return None                                 # sends in one direction bound one side only
        return {"offset": (low + high) / 2, "drift": 0.0, "t0": 0, "error": abs(high - low) / 2 + max(0, low - high), "broken": max(0.0, low - high), "used": len(sent), "scatter": None}
    t0 = a[keys[0]][1]
    at, ahead = [a[k][1] - t0 for k in keys], [b[k][2] - a[k][2] for k in keys]
    drift = 0.0
    if len(keys) >= 8 and at[-1] > at[0]:
        half = len(keys) // 2                           # each point with the one half the run later: the median of those slopes is hard to mislead
        slopes = [(ahead[i + half] - ahead[i]) / (at[i + half] - at[i]) for i in range(len(keys) - half) if at[i + half] > at[i]]
        drift = statistics.median(slopes) if slopes else 0.0
        left = [y - drift * x for x, y in zip(at, ahead)]
        plain = statistics.median(ahead)
        middle = statistics.median(left)
        if sum(abs(y - middle) for y in left) > 0.8 * sum(abs(y - plain) for y in ahead):
            drift = 0.0                                 # a drift that explains little of the scatter is noise
    low = max(b[k][0] - a[k][1] - drift * x for k, x in zip(keys, at))
    high = min(b[k][1] - a[k][0] - drift * x for k, x in zip(keys, at))
    low = max([low, *(x[1] - drift * (x[0] - t0) for x in sent if x[1] is not None)])
    high = min([high, *(x[2] - drift * (x[0] - t0) for x in sent if x[2] is not None)])
    best = statistics.median(y - drift * x for x, y in zip(at, ahead))
    broken = max(0.0, low - high)
    if not broken:
        best = min(max(best, low), high)
    return {"offset": best, "drift": drift, "t0": t0, "error": max(abs(best - low), abs(high - best)), "broken": broken, "used": len(keys),
            "scatter": sorted(abs(y - drift * x - best) for x, y in zip(at, ahead))[int(0.95 * (len(keys) - 1))]}


class Clocks:
    """The one clock, and how to get each rank's times onto it."""

    def __init__(self):
        self.of, self.to, self.notes, self.first = {}, {}, [], None

    def solve(self, seen, of, sent=None):
        """`seen` is {clock: {key: (last arrival, first exit, mean exit)}}, `of` is {rank: clock}, `sent` {(clock a, clock b): [(when, least, most)]} of how far b is ahead."""
        self.of, sent = of, sent or {}
        beside = defaultdict(list)
        for c, d in sent:
            beside[c].append(d)
        where = defaultdict(list)
        for c in seen:
            for k in seen[c]:
                where[k].append(c)
        order = sorted(set(of.values()), key=lambda c: min(r for r, x in of.items() if x == c) if len(of) < 500 else c)
        todo = {c: None for c in order}
        while todo:
            root = max(todo, key=lambda c: len(seen.get(c, ()))) if self.to else next(iter(todo))
            del todo[root]
            inside = self.inside(seen.get(root, {}))
            if self.first is None:
                self.first = root
                self.to[root] = {"offset": 0.0, "drift": 0.0, "t0": 0, "error": inside, "broken": inside, "used": 0, "via": None, "scatter": None}
            else:                                       # nothing ties it to the first clock
                self.to[root] = None
            line = deque([root])
            while line and self.to[root] is not None:
                c = line.popleft()
                for d in dict.fromkeys([*(x for k in seen.get(c, ()) for x in where[k]), *beside[c]]):
                    if d in todo:
                        got = fit(seen.get(c, {}), seen.get(d, {}), sent.get((c, d), ()))
                        if got is None:
                            continue
                        base = self.to[c]
                        got["error"] += base["error"]
                        got["via"] = c
                        got["broken"] = max(got["broken"], self.inside(seen.get(d, {})))
                        self.to[d] = got
                        del todo[d]
                        line.append(d)
        return self

    @staticmethod
    def inside(mine) -> float:
        """How far ranks that should share a clock contradict each other."""
        return float(max((max(0, x[0] - x[1]) for x in mine.values()), default=0))

    def one(self, rank, t):
        """A rank's time on the one clock, or None when nothing ties it to the others."""
        c = self.of[rank]
        while True:
            x = self.to[c]
            if x is None:
                return None
            if x["via"] is None:
                return t
            y = t - x["offset"]
            t = y - x["drift"] * (y - x["t0"])
            c = x["via"]

    def error(self, rank):
        x = self.to[self.of[rank]]
        return None if x is None else x["error"]

    def said(self) -> dict:
        known = [x for x in self.to.values() if x]
        return {"clocks": len(self.to), "first": self.first, "tied": len(known), "error": max((x["error"] for x in known), default=None), "scatter": max((x["scatter"] for x in known if x["scatter"] is not None), default=None), "alone": sum(x is None for x in self.to.values()),
                "largest_offset": max((abs(x["offset"]) for x in known), default=0.0), "largest_drift": max((abs(x["drift"]) for x in known), default=0.0),
                "contradictions": max((x["broken"] for x in known), default=0.0), "worst": sorted(((x["error"], c) for c, x in self.to.items() if x), reverse=True)[:5]}
