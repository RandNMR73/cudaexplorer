"""Labels a program put on its own work, and why some of them are slow. Reads what moments.h wrote.

A label's calls are added up exactly, in the boxes of perf/parts.py. Of single calls, the first 2,000 of each thread are kept, then some drawn at random, and always the slowest.
A slow one is compared with ordinary ones of the same label, part by part: what it waited for, line by line; its own work, by instructions; the core it was on; the kernel's work.
The parts of one call add up to its time. What nothing explains is said to be unexplained.
"""
from __future__ import annotations

import statistics
import struct
from bisect import bisect_left, bisect_right
from collections import Counter, defaultdict

import parts
from record import NO_CORE

from . import records as R

LABEL, SUM, REGION, MOMENT, RING, HOLD, ORDER, GONE, OPEN, LOCK_NAME, FULL, EACH = range(48, 60)
S_REGION, S_GAP, S_VALUE, S_HELD, S_WAIT = range(1, 6)
SLOW, DRAWN, COUNTED, FAULTS, KEYED, CROSSED, FRAME, NVTX, AGAIN = (1 << i for i in range(9))
G_CALL, G_REGION, G_HOLD, G_EVENT, G_VALUE = range(5)
FROM = ("program", "nvtx", "nvtx", "signpost", "record_function", "function")      # the last: no label, but every call of a function (calls.h)
NONE = 1 << 63
FEW, FEWEST_SLOW = 20, 3            # fewer calls than FEW, or fewer slow ones than FEWEST_SLOW: too few to say why
FAULT = 4e-6
LEAST = 2e-6                        # less than this over the median isn't slow: a label itself, and the clock's step of 42 ns, are of that size
MOST_ROWS = 60


class Raw:
    """What moments.h wrote in one process."""

    def __init__(self):
        self.labels, self.sums, self.regions, self.moments, self.rings, self.holds, self.orders = {}, [], [], [], {}, [], []
        self.gone, self.open, self.lock_names, self.no_room, self.over, self.strays, self.each = defaultdict(list), [], {}, 0, 0, 0, None

    def take(self, kind, w, j, end, extra, tid):
        if kind == REGION:
            flags = w[j + 2] >> 32
            at = j + 5
            counts = w[at:at + 8].tolist() if flags & COUNTED else None
            faults = w[at + (8 if counts else 0)] if flags & FAULTS else None
            n = w[j + 3]
            self.regions.append(Region(w[j] * R.TICK, w[j + 1] * R.TICK, w[j + 2] & 0xFFFFFFFF, flags, None if n == NONE else n - (1 << 64) * (n >> 63), w[j + 4], tid, counts, faults))
        elif kind == SUM:
            s = Sum()
            s.kind, s.inner, s.tid, s.a, s.stack = w[j] & 0xFFFFFFFF, w[j] >> 32, w[j + 1], w[j + 2], w[j + 3]
            s.n, s.d = w[j + 8], struct.unpack("<3d", bytes(w[j + 9:j + 12]))
            waits, boxes, at = w[j + 12] & 0xFFFFFFFF, w[j + 12] >> 32, j + 14
            s.waited = {x >> 56: (x & (1 << 56) - 1) * R.TICK for x in w[at:at + waits].tolist()}
            s.time = {"count": w[j + 4], "total": w[j + 5], "min": w[j + 6], "max": w[j + 7],
                      "hist": {str(x >> 40): x & (1 << 40) - 1 for x in w[at + waits:at + waits + boxes].tolist()}} if w[j + 4] else None
            self.sums.append(s)
        elif kind == HOLD:
            self.holds.append((w[j] * R.TICK, w[j + 1] * R.TICK, w[j + 2], w[j + 3], w[j + 4], tid))
        elif kind == MOMENT:
            v = w[j + 2]
            event = w[j + 1] >> 32 == G_EVENT
            self.moments.append((w[j] * R.TICK, w[j + 1] & 0xFFFFFFFF, event, (None if v == NONE else v - (1 << 64) * (v >> 63)) if event else struct.unpack("<d", bytes(w[j + 2:j + 3]))[0], tid))
        elif kind == RING:
            self.rings[tid, w[j], w[j + 2]] = (bool(w[j + 3]), [(w[k] * R.TICK, (w[k + 1] & (1 << 40) - 1) * R.TICK, w[k + 1] >> 60, w[k + 1] >> 40 & 0xFFFFF, w[k + 2], w[k + 3]) for k in range(j + 4, end, 4)])
        elif kind == ORDER:
            self.orders.append((w[j] * R.TICK, w[j + 1], w[j + 2], w[j + 3], [tuple(w[k:k + 3]) for k in range(j + 4, end, 3)], tid))
        elif kind == GONE:
            self.gone[w[j + 1]].append(w[j] * R.TICK)
        elif kind == LABEL:
            text = bytes(w[j + 4:end])[:extra]
            self.labels[w[j]] = (text[:w[j + 1]].decode("utf-8", "replace"), text[w[j + 1]:].decode("utf-8", "replace"), w[j + 2], FROM[min(w[j + 3], len(FROM) - 1)])
        elif kind == OPEN:
            self.open.append((w[j] * R.TICK, w[j + 1], w[j + 2]))
        elif kind == LOCK_NAME:
            self.lock_names[w[j]] = bytes(w[j + 1:end])[:extra].decode("utf-8", "replace")
        elif kind == EACH:
            self.each = {"id": w[j], "calls": w[j + 1], "stopped": bool(w[j + 2]), "floor": w[j + 3] * R.TICK, "given_up": w[j + 4], "open": w[j + 5]}
        elif kind == FULL:
            self.no_room, self.over, self.strays = max(self.no_room, w[j]), self.over + w[j + 1], self.strays + w[j + 2]


class Sum:
    __slots__ = ("kind", "inner", "tid", "a", "stack", "n", "d", "waited", "time")


class Region:
    """One call of a label. `counts`: instructions, cycles, user and kernel time on the fast cores, then the same on the efficient ones."""
    __slots__ = ("t0", "t1", "id", "flags", "number", "tid", "by", "counts", "faults")

    def __init__(self, *a):
        self.t0, self.t1, self.id, self.flags, self.number, self.tid, self.by, self.counts, self.faults = a


def middle(t, q) -> float:
    """The middle of the range parts.quantile gives, in seconds."""
    lo, hi = parts.quantile(t, q)
    return (lo + hi) / 2e9


class Parts:
    """Splits single calls of a label into what took their time."""

    def __init__(self, run, names, at, locks):
        self.run, self.names, self.at, self.locks = run, names, at, locks
        self.ends, self.small, self.looks = {}, {}, {}

    def calls(self, p, tid, a, b):
        rows = p.calls.get(tid, [])
        if (p, tid) not in self.ends:
            self.ends[p, tid] = [c.t1 for c in rows]
        i = bisect_right(self.ends[p, tid], a)
        while i < len(rows) and rows[i].t0 < b:
            yield rows[i]
            i += 1

    def samples(self, p, tid, a, b, kernel=False):
        """{function of the person's own: seconds seen running}, with the line most often seen. `kernel`: only the time the kernel worked for it."""
        rows = p.samples.get(tid, [])
        if (p, tid) not in self.looks:
            self.looks[p, tid] = [s.t for s in rows]
        i, out, lines = bisect_right(self.looks[p, tid], a), Counter(), defaultdict(Counter)
        while i < len(rows) and rows[i].t < b:
            s = rows[i]
            used = (s.system - rows[i - 1].system if kernel else s.user - rows[i - 1].user) if i else 0
            line = self.at(p, s.stack)
            if line and used > 0:
                out[line[2], line[0]] += used
                lines[line[2], line[0]][line[1]] += used
            i += 1
        return out, lines

    def split(self, p, r) -> dict:
        """{(cause, what, file, line): seconds} for one call, and how it was found. The keys None stand for its own work and for what is unexplained."""
        out, wall, waited = defaultdict(float), r.t1 - r.t0, 0.0
        for c in self.calls(p, r.tid, r.t0, r.t1):
            t = min(c.t1, r.t1) - max(c.t0, r.t0)
            cause, item = self.run.meaning(p, c)[:2]
            line = self.at(p, c.stack)
            out[(cause, item, *(line[:2] if line else (None, None)))] += t
            waited += t
        many = p.many.get(r.tid, [])
        if (p, r.tid) not in self.small:
            self.small[p, r.tid] = [m.t1 for m in many]
        i = bisect_left(self.small[p, r.tid], r.t0)
        while i < len(many) and many[i].t0 < r.t1:
            m = many[i]
            i += 1
            share = 1.0 if m.t1 <= m.t0 else (min(m.t1, r.t1) - max(m.t0, r.t0)) / (m.t1 - m.t0)
            if share > 0:
                k, line = p.kinds[m.kind], self.at(p, m.stack)
                memory = k in ("malloc", "free")
                t = min(m.spent * share, max(0.0, wall - waited))
                out[("overhead" if memory else "system", "memory allocation" if memory else f"system call: {k}", *(line[:2] if line else (None, None)))] += t
                waited += t
        left = max(0.0, wall - waited)
        if r.counts:
            user, kernel = (r.counts[2] + r.counts[6]) * R.TICK, (r.counts[3] + r.counts[7]) * R.TICK
        else:
            clock = self.run.clocks[p, r.tid]
            user, kernel = max(0.0, clock.at(r.t1) - clock.at(r.t0)), 0.0
        user = min(user, left)
        kernel = min(kernel, left - user)
        faults = min(kernel, (r.faults or 0) * FAULT)
        out["compute", "own work", None, None] += user
        out["system", "page faults", None, None] += faults
        out["system", "other work in the kernel", None, None] += kernel - faults
        out["system", NO_CORE, None, None] += left - user - kernel
        return out


def reasons(parts_, p, r, usual, normal, over) -> list:
    """Why one slow call took longer than ordinary ones: each part that grew enough to make it slow by itself, or else the one that grew the most."""
    grew = sorted(((v - usual.get(k, 0.0), k) for k, v in parts_.split(p, r).items()), key=lambda x: -x[0])
    enough = [x for x in grew if x[0] >= max(1e-9, over - normal["wall"])] or grew[:1]
    return [reason(parts_, p, r, key, more, usual, normal) for more, key in enough[:3]]


def reason(parts_, p, r, key, grew, usual, normal) -> dict:
    over = max(1e-12, (r.t1 - r.t0) - normal["wall"])
    cause, what, file, line = key
    got = {"cause": cause, "reason": what, "file": file, "line": line, "by": None, "grew": grew, "part": min(1.0, max(0.0, grew) / over), "source": "measured"}
    if what == "own work":
        ran, lines = parts_.samples(p, r.tid, r.t0, r.t1)
        for f in ran:
            ran[f] -= normal["functions"].get(f, 0.0)
        (function, where), seen = max(ran.items(), key=lambda x: x[1], default=((None, None), 0))
        counts, plain = r.counts, normal["counts"]
        slow_core = more = 0.0
        if counts and plain:
            slow_core = counts[6] / max(1, counts[2] + counts[6]) - plain["slow_core"]
            more = (counts[0] + counts[4]) / max(1.0, plain["instructions"]) - 1
        if slow_core > 0.3 and more < 0.5:
            got.update(cause="system", reason="the same work on a slower core (an efficient one)", said=f"{100 * (slow_core + plain['slow_core']):.0f}% of its time on efficient cores, "
                       f"{100 * plain['slow_core']:.0f}% in ordinary ones; {more:+.0%} instructions")
        elif counts and plain and more < 0.15:
            cycles = (counts[1] + counts[5]) / max(1, counts[0] + counts[4]) / max(1e-9, plain["cycles"] / max(1.0, plain["instructions"]))
            got.update(cause="memory" if cycles > 1.3 else "system", reason="the same instructions took more cycles each (memory, or a core that was shared)" if cycles > 1.3 else "the same work at a lower clock",
                       said=f"{more:+.0%} instructions, {cycles - 1:+.0%} cycles for each")
        else:
            if function and seen > 0:
                got.update(reason=f"more work of its own, in {function}", file=where, line=lines[function, where].most_common(1)[0][0], source="sampled")
            else:
                got.update(reason="more work of its own")
            if counts and plain:
                got["said"] = f"{more + 1:.1f} times the instructions"
    elif what == NO_CORE:
        got["source"] = "sampled"
        if not r.counts:
            got.update(cause=None, reason="not on a core, and nothing says why")
    elif what in ("page faults", "other work in the kernel"):
        ran, lines = parts_.samples(p, r.tid, r.t0, r.t1, kernel=True)
        top = max(ran.items(), key=lambda x: x[1], default=None)
        if top:
            got.update(file=top[0][1], line=lines[top[0]].most_common(1)[0][0])
        if what == "page faults":
            got.update(source="sampled", said=f"{r.faults:,} page faults in the program meanwhile, {normal['faults']:,.0f} in ordinary ones")
    elif cause == "sync" and parts_.locks:
        got["by"] = parts_.locks.blamed(p, r.tid, r.t0, r.t1, file, line)
    return got


def threshold(tally) -> tuple:
    """Where slow begins: (seconds, box). It uses the spread below the middle, so that many slow calls don't hide themselves."""
    p50, p25 = middle(tally, 0.5), middle(tally, 0.25)
    box = parts.bucket(int((p50 + max(0.5 * p50, 4 * (p50 - p25), LEAST)) * 1e9)) + 1
    return parts.edges(box)[0] / 1e9, box


def slow_calls(calls) -> dict | None:
    """A label's `slow` for a backend that knows only when each call began and ended: [(start, end, unit, number or None)] in seconds. No reason is claimed, so `groups` is empty."""
    tally = None
    for a, b, _, _ in calls:
        tally = parts.add(tally, max(0, int((b - a) * 1e9)))
    if not tally:
        return None
    over, box = threshold(tally)
    slow = sorted((c for c in calls if parts.bucket(max(0, int((c[1] - c[0]) * 1e9))) >= box), key=lambda c: c[0] - c[1])
    return {"over": over, "count": len(slow), "looked_at": len(slow), "few": tally["count"] < FEW or len(slow) < FEWEST_SLOW, "extra": sum(b - a - middle(tally, 0.5) for a, b, _, _ in slow), "both": 0, "groups": [], "source": "measured",
            "examples": [{"start": a, "end": b, "number": n, "unit": u, "reasons": [], "parts": []} for a, b, u, n in slow[:8]]} if slow else None


def slow_ones(parts_, name, tally, rows, start, called) -> dict | None:
    """What counts as slow for this label, how many were, and why. `rows` are (process, call)."""
    over, box = threshold(tally)
    p50 = middle(tally, 0.5)
    count = sum(n for b, n in tally["hist"].items() if int(b) >= box)
    if not count:
        return None
    slow = sorted((x for x in rows if x[1].t1 - x[1].t0 >= over), key=lambda x: x[1].t0 - x[1].t1)
    few = tally["count"] < FEW or count < FEWEST_SLOW
    out = {"over": over, "count": count, "looked_at": len(slow), "few": few, "extra": 0.0, "groups": [], "examples": [], "source": "measured"}
    plain = [x for x in rows if x[1].t1 - x[1].t0 <= p50 * 1.2 and not x[1].flags & SLOW]
    plain = plain[:: max(1, len(plain) // 200)]
    usual, normal = ordinary(parts_, plain)
    out["extra"] = sum(max(0.0, r.t1 - r.t0 - (normal["wall"] or p50)) for _, r in slow) * count / max(1, len(slow))
    found, why = defaultdict(list), []
    for p, r in slow[:2000]:
        if r.flags & CROSSED:
            got = [{"cause": None, "reason": "it began on one thread and ended on another, so what it waited for isn't known", "file": None, "line": None, "by": None, "part": 0.0, "grew": 0.0, "source": "measured"}]
        else:
            got = reasons(parts_, p, r, usual, normal, over) if plain else []
        why.append((p, r, got))
        for g in () if few else got:
            by = g["by"]
            found[g["cause"], g["reason"], g["file"], g["line"], by and (by["file"], by["line"])].append({**g, "start": max(0.0, r.t0 - start), "number": r.number})
    out["both"] = 0 if few else sum(len(got) > 1 for _, _, got in why)
    for (cause, said, file, line, _), some in sorted(found.items(), key=lambda x: (x[0][1] == NO_CORE, -sum(g["grew"] for g in x[1]))):       # what a change can save comes first
        words = [g["said"] for g in some if g.get("said")]
        out["groups"].append({"count": len(some), "reason": said, "cause": cause, "seconds": sum(g["grew"] for g in some) / len(some), "part": statistics.median(g["part"] for g in some),
                              "file": file, "line": line, "by": some[0]["by"], "detail": words[len(words) // 2] if words else None, "calls": [{"start": g["start"], "number": g["number"]} for g in some[:50]], "source": some[0]["source"]})
    for p, r, got in why[:8]:
        out["examples"].append({"start": max(0.0, r.t0 - start), "end": r.t1 - start, "number": r.number, "unit": called.get((p, r.tid)), "reasons": [g["reason"] for g in got] if not few else [],
                                "parts": shown(parts_.split(p, r)) if not r.flags & CROSSED else [], "lately": recent(p, r, parts_)})
    if plain:
        out["ordinary"] = {"seconds": normal["wall"], "looked_at": len(plain), "parts": shown(usual)}
    return out


def ordinary(parts_, rows) -> tuple:
    """The mean of ordinary calls, part by part."""
    usual, functions, counted, faults = defaultdict(float), defaultdict(float), [], []
    for p, r in rows:
        if r.flags & CROSSED:
            continue
        for k, v in parts_.split(p, r).items():
            usual[k] += v / len(rows)
        for f, v in parts_.samples(p, r.tid, r.t0, r.t1)[0].items():
            functions[f] += v / len(rows)
        if r.counts:
            counted.append(r.counts)
        if r.faults is not None:
            faults.append(r.faults)
    counts = None
    if counted:
        n = len(counted)
        counts = {"instructions": sum(c[0] + c[4] for c in counted) / n, "cycles": sum(c[1] + c[5] for c in counted) / n,
                  "slow_core": sum(c[6] for c in counted) / max(1, sum(c[2] + c[6] for c in counted))}
    return usual, {"wall": statistics.fmean(r.t1 - r.t0 for _, r in rows) if rows else 0.0, "functions": functions, "counts": counts, "faults": statistics.fmean(faults) if faults else 0.0}


def shown(split) -> list:
    whole = sum(split.values()) or 1
    return [{"name": what, "cause": cause, "seconds": v, "file": f, "line": n} for (cause, what, f, n), v in sorted(split.items(), key=lambda x: -x[1])[:8] if v >= 0.005 * whole]


def recent(p, r, parts_) -> dict | None:
    """What the thread did in one slow call, one thing after another, from the ring that was saved when it ended."""
    got = p.marks.rings.get((r.by, round(r.t0 / R.TICK), r.id))
    if not got:
        return None
    lost, rows = got
    told = Counter()
    for t0, dt, type_, kind, a, b in rows:
        name = {G_CALL: lambda: p.kinds.get(kind, "call"), G_REGION: lambda: p.marks.labels.get(a, ("?",))[0], G_HOLD: lambda: "holding a lock", G_EVENT: lambda: p.marks.labels.get(a, ("?",))[0],
                G_VALUE: lambda: p.marks.labels.get(a, ("?",))[0]}[type_]()
        told[name] += 1
    long = sorted(rows, key=lambda x: -x[1])[:6]
    return {"kept": len(rows), "lost": lost, "counts": dict(told.most_common(8)),
            "longest": [{"at": t0 - r.t0, "seconds": dt, "name": p.kinds.get(kind, "call") if type_ == G_CALL else "holding a lock" if type_ == G_HOLD else p.marks.labels.get(a, ("?",))[0]} for t0, dt, type_, kind, a, _ in sorted(long)]}


def labels(run, names, at, locks, called, start) -> list:
    """The record's `labels`: one entry for each name, over every thread and process of the run."""
    rows, singles = {}, defaultdict(list)
    for p in run.all:
        for s in p.marks.sums:
            if s.kind not in (S_REGION, S_GAP, S_VALUE) or s.a not in p.marks.labels:
                continue
            name, file, line, by = p.marks.labels[s.a]
            kind = {S_REGION: "region", S_GAP: "event", S_VALUE: "value"}[s.kind]
            row = rows.setdefault((name, kind), {"name": name, "kind": kind, "from": by, "file": file or None, "line": line or None, "count": 0, "time": None, "waits": [], "slow": None, "threads": set(),
                                                 "source": "measured", "_waited": Counter(), "_values": []})
            row["count"] += s.time["count"] if kind == "region" and s.time else s.n
            row["time"] = parts.merge(row["time"], s.time) if s.time else row["time"]
            row["threads"].add((p, s.tid))
            for k, v in s.waited.items():
                row["_waited"][p.kinds.get(k, "?")] += v
            if kind == "value" and s.n:
                row["_values"].append((s.n, *s.d))
        for r in p.marks.regions:
            if r.id in p.marks.labels:
                singles[p.marks.labels[r.id][0]].append((p, r))
    split = Parts(run, names, at, locks)
    out = []
    for row in sorted(rows.values(), key=lambda x: (x["kind"] != "region", -(x["time"] or {"total": 0})["total"], -x["count"]))[:MOST_ROWS]:
        waited, values = row.pop("_waited"), row.pop("_values")
        some = singles.get(row["name"], [])
        if row["kind"] == "region" and row["time"]:
            if row["from"] == "function" and some:         # our own thread times these, so what they wait for is added up from the calls that were kept
                for p, r in some:
                    for c in split.calls(p, r.tid, r.t0, r.t1):
                        waited[p.kinds[c.kind]] += (min(c.t1, r.t1) - max(c.t0, r.t0)) * row["count"] / len(some)
                row["threads"] = {(p, r.tid) for p, r in some}
            row["waits"] = waits_of(split, some, waited)
            row["slow"] = slow_ones(split, row["name"], row["time"], some, start, called)
        if values:
            n = sum(v[0] for v in values)
            row["value"] = {"mean": sum(v[1] for v in values) / n, "least": min(v[2] for v in values), "most": max(v[3] for v in values)}
        row["threads"] = len(row["threads"])
        out.append(row)
    return out


def waits_of(split, some, waited) -> list:
    """The exact time each kind of call took inside this label, shared among what it waited for as the calls that were written down were."""
    seen = defaultdict(Counter)
    for p, r in some[:20_000]:
        if r.flags & CROSSED:
            continue
        for c in split.calls(p, r.tid, r.t0, r.t1):
            line = split.at(p, c.stack)
            cause, item = split.run.meaning(p, c)[:2]
            seen[p.kinds[c.kind]][(cause, item, *(line[:2] if line else (None, None)))] += c.t1 - c.t0
    out = defaultdict(float)
    for kind, t in waited.items():
        whole = sum(seen[kind].values())
        for key, v in (seen[kind].items() if whole else [(("system", f"system call: {kind}", None, None), 1.0)]):
            out[key] += t * v / (whole or 1.0)
    return [{"cause": c, "item": i, "seconds": v, "file": f, "line": n, "source": "measured"} for (c, i, f, n), v in sorted(out.items(), key=lambda x: -x[1])[:8] if v > 1e-6]


def steps(run, start) -> list:
    """The record's `steps`: regions that carry a number of the program's own (perf/FORMAT.md, "Parts of a job")."""
    out = []
    for p in run.all:
        for r in p.marks.regions:
            if r.number is not None and r.number >= 0 and r.id in p.marks.labels:
                out.append({"name": p.marks.labels[r.id][0], "step": r.number, "start": max(0.0, r.t0 - start), "end": max(0.0, r.t1 - start), "from": "program", "source": "measured"})
    out.sort(key=lambda s: (s["start"], s["name"], s["step"]))
    return out[:20_000]


def caveats(run) -> list:
    out = []
    marks = [p.marks for p in run.all]
    if sum(m.no_room for m in marks):
        out.append("There were more names of labels than can be kept (4,000), or too many regions with a key at once: the rest were added up as one or left out. Put what changes into the number, not into the name.")
    if sum(m.strays for m in marks):
        out.append(f"{sum(m.strays for m in marks):,} regions were ended that had not begun on that thread. They aren't counted: a region that ends on another thread needs a key.")
    for e in (m.each for m in marks if m.each):
        name = next((m.labels[e["id"]][0] for m in marks if m.each is e and e["id"] in m.labels), "the function")
        out.append(f"The calls of {name} were timed by stopping its thread twice in each. A call that begins right after another ended can be missed, so the count can be a little low. It adds about {e['floor'] * 1e6:.0f} us to each time, more when the Mac is busy, and slows the program down: compare its calls with one another, not with "
                   "a time from elsewhere. " + ("Only the first 50,000 calls were timed. " if e["stopped"] else "") + (f"{e['given_up']:,} calls inside calls of itself were given up. " if e["given_up"] else "")
                   + "A call that ends by an exception thrown through it is counted until its caller's line comes round again.")
    still = Counter(p.marks.labels.get(i, ("?",))[0] for p in run.all for _, i, _ in p.marks.open)
    if still:
        out.append("Still open when the program ended, and not counted: " + ", ".join(f"{n} of {name}" for name, n in still.most_common(4)) + ".")
    return out
