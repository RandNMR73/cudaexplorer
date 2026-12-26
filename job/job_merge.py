"""Many part summaries -> one summary of the job (docs/PERF_JOB.md). It reads the summaries twice, a few at a time, and never the recordings.

Waiting and moving. Everyone leaves an all-reduce together, so whoever came last was in it the shortest. That shortest time is what moving the data takes, and what the others spent
beyond it is waiting for the last one. This needs no shared clock. A send and its receive do need one, and what is closer than the clocks' error stays "too close to tell".
"""
from __future__ import annotations

import contextlib
import json
import math
import multiprocessing
import os
import sys
from array import array
from collections import OrderedDict, defaultdict
from pathlib import Path

HERE = Path(__file__).resolve().parent
for at in (HERE, HERE.parent / "perf"):
    if str(at) not in sys.path:
        sys.path.append(str(at))
import parts  # noqa: E402
import job_part as one  # noqa: E402
from job_clock import ANCHORS, TOGETHER, Clocks, clock_id, thin  # noqa: E402,F401

FORMAT = "job 1"
SPLIT = TOGETHER | {"permute"}          # a permute ties only neighbours, so what is called waiting there can also be a slower neighbour link
PAIR = {"send", "recv"}
CELLS = 1_300_000                       # of the grid of devices by steps, for each measure
CHUNK = 64                              # parts a worker holds at a time
MEASURES = ("own", "wait", "compute", "moving", "input", "host", "idle", "copy")


class Refused(Exception):
    """It can't be joined. The text says why."""


class Loader:
    """Parts by rank, the last few kept in memory."""

    def __init__(self, files, level, most=256):
        self.files, self.level, self.most, self.kept = files, level, most, OrderedDict()

    def get(self, rank):
        if rank in self.kept:
            self.kept.move_to_end(rank)
            return self.kept[rank]
        self.kept[rank] = x = Part(json.loads(Path(self.files[rank]).read_bytes()), rank, self.level)
        while len(self.kept) > self.most:
            self.kept.popitem(last=False)
        return x


def group_key(g, i) -> str:
    return json.dumps(g["ranks"], separators=(",", ":")) if g["ranks"] is not None else f"named {g['name']}"


class Part:
    """A summary with its rows unpacked. Rows are thinned to the coarsest level of the job, so that all parts hold the same exchanges."""

    def __init__(self, doc, rank, level=None):
        self.doc, self.rank = doc, rank
        self.steps = one.rows_of(doc["steps"], len(one.ROW))
        rows = one.rows_of(doc["comms"], len(one.COMM))
        k, j = level or doc["comms"]["level"]
        if [k, j] != list(doc["comms"]["level"]):
            out, carry, was = [], None, None
            for r in rows:
                if (r[2], r[3]) != was:
                    was, carry = (r[2], r[3]), [0, 0, 0, 0]
                if r[3] % k == 0 and r[4] % j == 0:
                    for i in range(4):
                        r[10 + i] += carry[i]
                    out.append(r)
                    carry = [0, 0, 0, 0]
                else:
                    carry = [x + y for x, y in zip(carry, r[10:14])]
            rows = out
        self.rows, self.every = rows, k
        self.groups = [group_key(g, i) for i, g in enumerate(doc["groups"])]
        self.sizes = [None if g["ranks"] is None else sum(x[1] for x in g["ranks"]) for g in doc["groups"]]
        zero = doc["part"]["clock"]["zero"] or 0
        self.zero = zero

    def key(self, r) -> tuple:
        """What names an exchange on every rank that took part."""
        op, loop = self.doc["ops"][r[1]], self.doc["loops"][r[2]]
        if op == "send":
            return (f"{self.rank}>{r[9]}", loop, r[3], r[4])
        if op == "recv":
            return (f"{r[9]}>{self.rank}", loop, r[3], r[4])
        return (self.groups[r[0]], loop, r[3], r[4])


# An exchange as it is known so far: how many came, the two shortest times and whose, the longest, and whether they agree on what it was
def seen_by(key, p, r, size):
    op = p.doc["ops"][r[1]]
    if op in PAIR:
        return [1, 0, 0, 0, 0, 0, op, r[8], True, 2, {op: (p.rank, r[5] + p.zero, r[6], r[7])}]
    return [1, r[6], p.rank, math.inf, -1, r[6], op, r[8], True, size, None]


def join(a, b):
    """The same exchange seen by two sets of ranks. In any order, and in any grouping."""
    if a[10] is not None or b[10] is not None:
        both = {**(a[10] or {}), **(b[10] or {})}
        return [a[0] + b[0], 0, 0, 0, 0, 0, "send" if "send" in both else a[6], max(a[7], b[7]), a[8] and b[8] and a[7] == b[7], 2, both]
    (d1, r1), (d2, r2) = sorted(((a[1], a[2]), (a[3], a[4]), (b[1], b[2]), (b[3], b[4])))[:2]
    same = a[6] == b[6] and (a[7] == b[7] or a[6] not in ("all_reduce", "barrier", "all_to_all"))
    return [a[0] + b[0], d1, r1, d2, r2, max(a[5], b[5]), min(a[6], b[6]), max(a[7], b[7]), a[8] and b[8] and same, a[9] or b[9], None]


def exchanges(ps, keep=None) -> dict:
    out = {}
    for p in ps:
        for r in p.rows:
            if keep and not keep(p, r):
                continue
            k = p.key(r)
            x = seen_by(k, p, r, p.sizes[r[0]])
            out[k] = join(out[k], x) if k in out else x
    return out


# --- first reading: who is there, which exchanges cross workers, and the clocks ---

def survey(args):
    """What must be known of each part before anything is added up."""
    out = []
    for f in args:
        try:
            d = json.loads(Path(f).read_bytes())
            if d.get("format") != one.FORMAT:
                raise ValueError(f"its format is {d.get('format')!r}, and this reads {one.FORMAT!r}")
            out.append({"file": f, "part": d["part"], "level": d["comms"]["level"], "kind": d["kind"], "tool": d["tool"], "machine": d["machine"], "made_up": d["made_up"], "source": d["source"], "rank_from": d["rank_from"],
                        "whole": d["whole"], "groups": [group_key(g, i) for i, g in enumerate(d["groups"])], "steps": d["steps"]["n"], "every": d["steps"]["every"], "notes": d["notes"], "from": d["from"], "events": d["events"],
                        "comms": d["comms"]["of"], "name": d.get("file", Path(f).name), "group_names": {group_key(g, i): g["name"] for i, g in enumerate(d["groups"])}})
        except (OSError, ValueError, KeyError, TypeError) as err:
            out.append({"file": f, "bad": f"{Path(f).name} can't be read: {err}"})
    return out


def first(args):
    """For a few parts: the exchanges that ranks outside them share, and the moments that tie the clocks."""
    files, level = args
    ps = [Part(json.loads(Path(f).read_bytes()), rank, level) for rank, f in files]
    here = {r for r, _ in files}
    closed = closed_groups(ps, here)
    ties = defaultdict(dict)
    for p in ps:
        c = clock_id(p.doc)
        rows = [r for r in p.rows if p.doc["ops"][r[1]] in TOGETHER]
        keys = thin([p.key(r) for r in rows])
        for r in rows:
            k = p.key(r)
            if k in keys:
                a, b = r[5] + p.zero, r[5] + r[6] + p.zero
                x = ties[c].get(k)
                ties[c][k] = (a, b, b, 1) if x is None else (max(a, x[0]), min(b, x[1]), x[2] + b, x[3] + 1)
    return exchanges(ps, lambda p, r: outside(p, r, closed, here)), dict(ties)


def closed_groups(ps, here) -> set:
    """Groups whose ranks are all among these parts."""
    out = set()
    for p in ps:
        for g, k in zip(p.doc["groups"], p.groups):
            if g["ranks"] is not None and k not in out and all(r in here for r in one.ranks_in(g["ranks"])):
                out.add(k)
    return out


def outside(p, r, closed, here) -> bool:
    return r[9] not in here if p.doc["ops"][r[1]] in PAIR else p.groups[r[0]] not in closed


def sends_between(shared, of) -> dict:
    """What sends between two clocks say of how far one is ahead: a message doesn't arrive before it was sent. The tightest of each pair."""
    got = defaultdict(list)
    for x in shared.values():
        if x[10] and len(x[10]) == 2 and x[8]:
            s, v = x[10]["send"], x[10]["recv"]
            a, b = of[s[0]], of[v[0]]
            if a != b:
                most = v[1] + v[2] - s[1]
                got[a, b].append((s[1], None, most))
                got[b, a].append((s[1], -most, None))
    return {k: sorted((r for r in rows if r[2] is not None), key=lambda r: r[2])[:512] + sorted((r for r in rows if r[1] is not None), key=lambda r: -r[1])[:512] for k, rows in got.items()}


# --- second reading: every part against what the others did ---

def waited(p, r, x, clocks) -> tuple:
    """(waiting, moving, whom it waited for, sure) of one rank in one exchange. Waiting is None when it can't be told apart from moving."""
    t, op = r[6], p.doc["ops"][r[1]]
    if x is None or not x[8] or x[0] < 2:
        return None, t, None, False
    if op in PAIR:
        s, v = x[10].get("send"), x[10].get("recv")
        if not s or not v:
            return None, t, None, False
        a, b = clocks.one(s[0], s[1]), clocks.one(v[0], v[1])
        if a is None or b is None:
            return None, t, None, False
        near = 0 if clocks.of[s[0]] == clocks.of[v[0]] and not clocks.to[clocks.of[s[0]]]["broken"] else (clocks.error(s[0]) or 0) + (clocks.error(v[0]) or 0)
        late = a - b if op == "recv" else b - a
        if abs(late) <= near:
            return None, t, None, False
        w = int(min(t, max(0, late)))
        return w, t - w, (s[0] if op == "recv" else v[0]) if w else None, True
    if op not in SPLIT:
        return None, t, None, False
    return t - x[1], x[1], x[2] if t > x[1] else None, x[9] is None or x[0] == x[9]


def link_of(p, r, hosts) -> str:
    """Whether an exchange left the machine."""
    g = p.doc["groups"][r[0]]
    ranks = [p.rank, r[9]] if p.doc["ops"][r[1]] in PAIR else one.ranks_in(g["ranks"]) if g["ranks"] is not None else list(hosts)
    known = {hosts.get(x) for x in ranks}
    if None in known:
        return "unknown"
    return "between machines" if len(known) > 1 else "inside a machine"


def second(args):
    """For a few parts: a row for each device, its row of the grid, and sums for the job."""
    files, level, shared, clocks, hosts, columns = args
    ps = [Part(json.loads(Path(f).read_bytes()), rank, level) for rank, f in files]
    here = {r for r, _ in files}
    closed = closed_groups(ps, here)
    local = exchanges(ps, lambda p, r: not outside(p, r, closed, here))
    at = {c: i for i, c in enumerate(columns)}
    out = {"devices": [], "grid": [], "steps": {}, "ops": {}, "late": {}, "pairs": {}, "odd": 0, "alone": 0}
    links = {}
    for p in ps:
        d = p.doc
        per, tot = defaultdict(lambda: [0, 0]), {"wait": 0, "maybe": 0, "moving": 0, "unsplit": 0}
        for r in p.rows:
            k = p.key(r)
            x = local.get(k) or shared.get(k)
            op = d["ops"][r[1]]
            w, moving, whom, sure = waited(p, r, x, clocks)
            out["odd"] += not x[8]
            out["alone"] += x[0] < 2
            exposed = r[7]
            seen = 0 if w is None else max(0, exposed - moving)         # the part of the waiting that nothing hid for certain
            per[r[2], r[3]][0] += seen
            per[r[2], r[3]][1] += exposed if w is None else 0
            tot["wait"] += seen
            tot["maybe"] += 0 if w is None else min(exposed, w)
            tot["unsplit"] += exposed if w is None else 0
            tot["moving"] += 0 if w is None else exposed - seen
            if (g := (op in PAIR, r[9] if op in PAIR else r[0], p.rank)) not in links:
                links[g] = link_of(p, r, hosts)
            size = r[8]
            y = out["ops"].setdefault((op, size, links[g]), {"time": None, "waiting": None, "moving": None, "exposed": None, "unsplit": None})
            y["time"], y["exposed"] = parts.add(y["time"], r[6]), parts.add(y["exposed"], exposed)
            if w is None:
                y["unsplit"] = parts.add(y["unsplit"], r[6])
            else:
                y["waiting"], y["moving"] = parts.add(y["waiting"], w), parts.add(y["moving"], moving)
            if whom is not None and seen:
                z = out["late"].setdefault(whom, [0, 0])
                z[0] += seen
                z[1] += 1
            if op == "recv" and w is not None or op in SPLIT and x[2] == p.rank and x[8]:           # once for each exchange: how fast it went, by who took part
                name = ("pair", f"{r[9]}>{p.rank}") if op == "recv" else ("group", p.groups[r[0]])
                key = (*name, op, size, links[g])
                out["pairs"][key] = parts.add(out["pairs"].get(key), moving)
        row = {m: array("f", [math.nan]) * len(columns) for m in MEASURES}
        detail = 0
        for s in p.steps:
            loop, length = d["loops"][s[0]], s[3] - s[2]
            kept = s[1] % p.every == 0
            wait = min(per[s[0], s[1]][0], s[5]) if kept else 0
            y = out["steps"].setdefault((loop, s[1]), [0, 0, 0, 0, -1, -1, -1, 0, 0])    # n, sum and most of the length, sum of own, most own, whose, second own, kept, and the length for the one with the most own
            y[0], y[1], y[2] = y[0] + 1, y[1] + length, max(y[2], length)
            if kept:
                detail += length
                own = length - wait - (min(per[s[0], s[1]][1], s[5] - wait))          # an exchange that can't be split may be all waiting, so it is no sign that this rank is late
                y[3], y[7] = y[3] + own, y[7] + 1
                y[8] = length if (own, -p.rank) > (y[4], -y[5]) else y[8]
                (y[4], _, y[5]), (y[6], _, _) = sorted([(y[4], -y[5], y[5]), (y[6], 1, -1), (own, -p.rank, p.rank)], reverse=True)[:2]
                i = at.get((loop, s[1]))
                if i is not None:
                    for m, v in zip(MEASURES, (own, wait, s[4], s[5] - wait, s[7], s[8], s[9], s[6])):
                        row[m][i] = v / 1e3
        w = d["whole"]
        start, end = clocks.one(p.rank, w["start"] + p.zero), clocks.one(p.rank, w["end"] + p.zero)
        near = d["numa"] or {}
        out["devices"].append({"rank": p.rank, "node": d["part"]["host"], "device": d["part"]["device"], "local_rank": d["part"]["local_rank"], "machine": d["machine"], "kind": d["kind"], "length": w["end"] - w["start"],
                               "start": start, "end": end, **{k: w[k] for k in one.KINDS}, "hidden": w["hidden"], "detail": detail, **tot, "caused": 0, "steps": d["steps"]["of"], "items": sum(s[11] for s in p.steps if s[11] >= 0) if p.steps and p.steps[0][11] >= 0 else None,
                               "memory": d["memory"], "copied": d["copied"]["total"] if d["copied"] else 0, "remote": near.get("remote_share"), "threads_away": near.get("threads_away"), "file": d.get("file")})
        out["grid"].append((p.rank, {m: row[m].tobytes() for m in MEASURES}))
    return out


def add_up(total, got):
    total["devices"] += got["devices"]
    total["grid"] += got["grid"]
    total["odd"] += got["odd"]
    total["alone"] += got["alone"]
    for k, y in got["steps"].items():
        x = total["steps"].get(k)
        if x is None:
            total["steps"][k] = y
            continue
        (a, _, ra), (b, _, _) = sorted([(x[4], -x[5], x[5]), (x[6], 1, -1), (y[4], -y[5], y[5]), (y[6], 1, -1)], reverse=True)[:2]
        long = x[8] if (x[4], -x[5]) > (y[4], -y[5]) else y[8]
        total["steps"][k] = [x[0] + y[0], x[1] + y[1], max(x[2], y[2]), x[3] + y[3], a, ra, b, x[7] + y[7], long]
    for k, y in got["ops"].items():
        x = total["ops"].get(k)
        total["ops"][k] = y if x is None else {m: parts.merge(x[m], y[m]) for m in y}
    for k, y in got["pairs"].items():
        total["pairs"][k] = parts.merge(total["pairs"].get(k), y)
    for k, y in got["late"].items():
        x = total["late"].setdefault(k, [0, 0])
        x[0], x[1] = x[0] + y[0], x[1] + y[1]


# --- the longest chain through the job ---

def line_of(p) -> list:
    """What a rank did from start to end, without holes: [step, kind of piece, {what: ns}, row or None]. Exchanges that overlap count once, for the first."""
    if getattr(p, "line", None):
        return p.line
    rows = defaultdict(list)
    for i, r in enumerate(p.rows):
        rows[r[2], r[3]].append(i)
    out, last = [], None
    for s in sorted(p.steps, key=lambda s: (s[2], s[3])):
        step, end = (s[0], s[1]), s[2]
        if last is not None and s[2] > last:
            out.append([step, "gap", {"idle": s[2] - last}, None])
        if step not in rows:
            out.append([step, "whole", {**dict(zip(one.KINDS, s[4:10])), "comm": 0, "unsplit": s[5]}, None])
            last = max(last or 0, s[3])
            continue
        left = dict(zip(one.KINDS, s[4:10]))
        for i in rows[step]:
            r = p.rows[i]
            if r[5] > end:
                did = {"compute": r[10], "input": r[11], "host": r[12], "copy": r[13]}
                did["idle"] = max(0, r[5] - end - sum(did.values()))
                out.append([step, "gap", did, None])
                for k in did:
                    left[k] -= did[k]
                end = r[5]
            new = max(0, r[5] + r[6] - end)
            seen = new * r[7] // r[6] if r[6] else 0
            out.append([step, "comm", {"seen": seen, "compute": new - seen}, i])
            left["compute"] -= new - seen
            end = max(end, r[5] + r[6])
        if s[3] > end:                                      # after the last exchange: what is left of the step's sums, and no more than there is time
            room, did = s[3] - end, {}
            for k in ("compute", "input", "host", "copy"):
                did[k] = min(room, max(0, left[k]))
                room -= did[k]
            out.append([step, "gap", {**did, "idle": room}, None])
        last = max(last or 0, s[3])
    p.line = out
    p.place = {x[3]: j for j, x in enumerate(out) if x[3] is not None}
    return out


def lead(p, r, x, clocks, seen) -> int:
    """How much earlier an exchange would have begun if the last to arrive had come sooner: beyond the second to last, that one holds everyone up. `seen` is what
    the rank we come from waited for certain; None when we are on the last one itself."""
    if x[10] is None:
        gap = (x[3] if x[3] != math.inf else x[1]) - x[1]
        return int(gap if seen is None else min(seen, gap))
    if seen is not None:
        return int(seen)
    s, v = x[10]["send"], x[10]["recv"]
    other, mine = (s, v) if v[0] == p.rank else (v, s)
    return int(min(other[2], max(0, clocks.one(mine[0], mine[1]) - clocks.one(other[0], other[1]))))


def chain(loader, shared, clocks, devices) -> dict:
    """Back from the end: at each exchange where a rank waited, go on with the rank it waited for. Every moment of the job is on it once."""
    ends = [(d["end"] if d["end"] is not None else d["length"], -d["rank"]) for d in devices]
    begins = [d["start"] for d in devices if d["start"] is not None]
    wall = max(e for e, _ in ends) - (min(begins) if begins else 0)
    by, saved, hops, steps, local, here = defaultdict(int), defaultdict(int), [], defaultdict(int), {}, set(loader.files)

    def known(p, r):
        k = p.key(r)
        if k in shared:
            return shared[k]
        pair = p.doc["ops"][r[1]] in PAIR
        name = tuple(sorted((p.rank, r[9]))) if pair else p.groups[r[0]]
        if name not in local:
            if len(local) > 64:
                local.clear()
            who = [q for q in (name if pair else one.ranks_in(p.doc["groups"][r[0]]["ranks"])) if q in here]
            local[name] = exchanges(map(loader.get, who), lambda q, s: (q.doc["ops"][s[1]] in PAIR) if pair else q.groups[s[0]] == name and q.doc["ops"][s[1]] not in PAIR)
        return local[name].get(k)

    def spend(p, step, kind, n):
        if n > 0:
            by[p.rank, kind] += n
            steps[p.rank, p.doc["loops"][step[0]], step[1]] += n
    p = loader.get(-max(ends)[1])
    at = len(line_of(p)) - 1
    while at >= 0:
        step, kind, did, i = line_of(p)[at]
        if kind != "comm":
            for k, n in did.items():
                spend(p, step, k, n)
            at -= 1
            continue
        r = p.rows[i]
        x = known(p, r)
        w, moving, whom, _ = waited(p, r, x, clocks)
        seen = 0 if w is None else max(0, did["seen"] - moving)
        if whom is not None and whom in here and whom != p.rank and seen > 0:
            q, k = loader.get(whom), p.key(r)
            j = next((j for j, y in enumerate(q.rows) if y[3] == r[3] and q.key(y) == k), None)
            if j is not None:
                line_of(q)
                spend(q, step if q.doc["loops"] == p.doc["loops"] else (q.rows[j][2], r[3]), "moving", min(moving, did["seen"]))
                gap = lead(p, r, x, clocks, seen)
                saved[whom] += gap
                hops.append([p.rank, whom, p.doc["loops"][r[2]], r[3], p.doc["ops"][r[1]], int(seen), int(gap)])
                p, at = q, q.place[j] - 1
                continue
        if w is not None and whom is None:                  # it came last itself, so the others waited for it
            saved[p.rank] += lead(p, r, x, clocks, None) * did["seen"] // max(1, r[6])
        spend(p, step, "unsplit" if w is None else "moving", did["seen"])
        spend(p, step, "compute", did["compute"])
        at -= 1
    kinds = defaultdict(int)
    for (_, k), n in by.items():
        kinds[k] += n
    return {"length": sum(by.values()), "wall": int(wall), "kinds": dict(kinds), "by": [[r, k, n] for (r, k), n in sorted(by.items(), key=lambda x: (-x[1], x[0]))[:40]], "ranks": len({r for r, _ in by}),
            "saves": sorted(([r, int(n)] for r, n in saved.items() if n > 0), key=lambda x: (-x[1], x[0]))[:40], "hops": len(hops), "worst": sorted(hops, key=lambda h: -h[5])[:200],
            "steps": [[*k, n] for k, n in sorted(steps.items(), key=lambda x: (-x[1], x[0]))[:200]]}


# --- all of it ---

@contextlib.contextmanager
def workers(n):
    """map() over processes, or in this one."""
    if n <= 1:
        yield map
        return
    with multiprocessing.get_context("spawn").Pool(n) as pool:
        yield lambda f, x: pool.imap_unordered(f, x)


def merge(files, extra=None, jobs=1) -> dict:
    """The job's summary from its part summaries. `extra` is job.json: limits of the links, and what the person knows better than the files."""
    files, extra, problems, notes = sorted(map(str, files)), extra or {}, [], []
    few = lambda x, n: [x[i:i + n] for i in range(0, len(x), n)]            # noqa: E731
    with workers(jobs if len(files) > 32 else 1) as run:
        rows = sorted((r for got in run(survey, few(files, CHUNK)) for r in got), key=lambda r: r["file"])
        problems += [r["bad"] for r in rows if "bad" in r]
        rows = [r for r in rows if "bad" not in r]
        rows = same_job(rows, problems, extra)
        if not rows:
            raise Refused("None of these files is a part of a job. " + " ".join(problems[:3]))
        by, level = {}, [max(r["level"][0] for r in rows), max(r["level"][1] for r in rows)]
        for r in rows:
            k = r["part"]["rank"]
            if k in by:
                problems.append(f"Rank {k} is there twice, in {by[k]['name']} and {r['name']}. Only the first is used.")
            else:
                by[k] = r
        ranks = sorted(by)
        worlds = {r["part"]["world"] for r in by.values()} - {None}
        if len(worlds) > 1:
            problems.append(f"The parts disagree on how many ranks the job had: {', '.join(map(str, sorted(worlds)))}. They may be from different runs.")
        world = max([*worlds, ranks[-1] + 1])
        missing = sorted(set(range(world)) - set(ranks))
        hosts = {k: by[k]["part"]["host"] for k in ranks}
        batches = few([(k, by[k]["file"]) for k in ranks], CHUNK)
        shared, ties = {}, defaultdict(dict)
        for some, tie in run(first, [(b, level) for b in batches]):
            for k, x in some.items():
                shared[k] = join(shared[k], x) if k in shared else x
            for c, x in tie.items():
                for k, y in x.items():
                    z = ties[c].get(k)
                    ties[c][k] = y if z is None else (max(y[0], z[0]), min(y[1], z[1]), y[2] + z[2], y[3] + z[3])
        clocks = Clocks().solve({c: {k: (y[0], y[1], y[2] / y[3]) for k, y in x.items()} for c, x in ties.items()}, of := {k: clock_id(by[k]) for k in ranks}, sends_between(shared, of))
        columns, every = pick_columns(rows, by, level, loader := Loader({k: by[k]["file"] for k in ranks}, level), len(ranks))
        total = {"devices": [], "grid": [], "steps": {}, "ops": {}, "late": {}, "pairs": {}, "odd": 0, "alone": 0}
        for got in run(second, [(b, level, shared, clocks, hosts, columns) for b in batches]):
            add_up(total, got)
    total["devices"].sort(key=lambda d: d["rank"])
    for d in total["devices"]:
        d["caused"], d["held"] = total["late"].get(d["rank"], [0, 0])
        if level[0] > 1 and d["detail"]:                                    # seen in some steps only, so they stand for the others
            for k in ("wait", "maybe", "moving", "unsplit", "caused"):
                d[k] = int(d[k] * d["length"] / d["detail"])
    grid = dict(total["grid"])
    out = {"format": FORMAT, "made_up": any(r["made_up"] for r in rows), "kinds": sorted({r["kind"] for r in rows}), "tools": sorted({r["tool"] for r in rows}), "source": "measured" if all(r["source"] == "measured" for r in rows) else "recorded",
           "machines": sorted({r["machine"] for r in rows if r["machine"]}), "job": next((r["part"]["job"] for r in rows if r["part"]["job"]), None), "world": world, "n": len(ranks), "hosts": len({h for h in hosts.values() if h}) or None, "missing": one.runs(missing) if missing else [],
           "events": sum(r["events"] for r in rows), "exchanges": sum(r["comms"] for r in rows), "level": level, "clock": clocks.said(), "aligned": {str(k): clocks.error(k) for k in ranks} if len(ranks) <= 64 else None,
           "columns": {"loops": [c[0] for c in columns], "steps": [c[1] for c in columns], "every": every}, "devices": total["devices"],
           "grid": {m: b"".join(grid[k][m] for k in ranks) for m in MEASURES},
           "steps": [[k[0], k[1], *[None if x in (math.inf, -math.inf) else x for x in v]] for k, v in sorted(total["steps"].items())],
           "ops": [{"op": k[0], "bytes": k[1], "link": k[2], **v} for k, v in sorted(total["ops"].items(), key=lambda x: (-x[1]["time"]["total"], str(x[0])))],
           "pairs": [{"what": k[0], "who": k[1], "op": k[2], "bytes": k[3], "link": k[4], "moving": v} for k, v in sorted(total["pairs"].items(), key=str)],
           "odd": total["odd"], "alone": total["alone"], "groups": names_of_groups(rows), "limits": extra.get("links") or {}, "folder": extra.get("folder"), "problems": problems,
           "steps_from": sorted({x for r in rows for x in r["from"]}), "notes": sorted_notes(rows)}
    out["chain"] = chain(loader, shared, clocks, out["devices"])
    out["compare"] = compare_work(loader, out)
    out["steady"] = steady(out)
    out["when"] = segments(loader, clocks, out)
    out["files"], out["clocks"] = {str(k): by[k]["file"] for k in ranks}, {"of": {str(k): c for k, c in clocks.of.items()}, "to": clocks.to}
    return out


def same_job(rows, problems, extra) -> list:
    """Give every part a rank of its own, or say why it is left out."""
    jobs = defaultdict(list)
    for r in rows:
        jobs[r["part"]["job"]].append(r)
    named = {j: x for j, x in jobs.items() if j is not None}
    if len(named) > 1:
        most = max(named, key=lambda j: (len(named[j]), j))
        out = sum(len(x) for j, x in named.items() if j != most)
        problems.append(f"There are parts of {len(named)} jobs here. {len(named[most])} of {most} are used, and {out} of the others are left out.")
        rows = [r for r in rows if r["part"]["job"] in (most, None)]
    without = [r for r in rows if r["part"]["rank"] is None]
    if without:
        if len(without) == len(rows):                                       # no part says its rank: machines in order of name, and devices in order inside them
            order = sorted(rows, key=lambda r: (str(r["part"]["host"]), r["part"]["local_rank"] if r["part"]["local_rank"] is not None else 1 << 30, r["name"]))
            for i, r in enumerate(order):
                r["part"]["rank"] = i
            problems.append("No part says its rank, so they are numbered here by machine, device and file name.")
        else:
            problems.append(f"{len(without)} parts don't say their rank and are left out: {', '.join(r['name'] for r in without[:4])}.")
            rows = [r for r in rows if r["part"]["rank"] is not None]
    guessed = [r for r in rows if r["rank_from"]]
    if guessed:
        problems.append(f"{len(guessed)} parts don't say their rank inside, so it is taken from {guessed[0]['rank_from']}.")
    for r in rows:                                                          # what is worked with later is the file, so the rank goes along by file
        r["part"]["rank"] = int(r["part"]["rank"])
    return rows


def names_of_groups(rows) -> list:
    seen = {}
    for r in rows:
        for k, name in r["group_names"].items():
            seen.setdefault(k, name)
    return [{"key": k, "name": n} for k, n in sorted(seen.items())[:4096]]


def sorted_notes(rows) -> list:
    """What the parts say of themselves, each sentence once with how many say it."""
    count = defaultdict(int)
    for r in rows:
        for n in r["notes"]:
            count[n] += 1
    return [n if c == 1 or c == len(rows) else f"{n} (in {c:,} of {len(rows):,} parts)" for n, c in sorted(count.items(), key=lambda x: (-x[1], x[0]))][:40]


def pick_columns(rows, by, level, loader, n) -> tuple:
    """The steps the grid shows: those that all parts keep in detail, thinned again by step number when there are too many cells."""
    some = sorted(by)
    some = [some[0], some[len(some) // 2], some[-1]] if len(some) > 3 else some
    steps = sorted({(p.doc["loops"][s[0]], s[1]) for k in some for p in [loader.get(k)] for s in p.steps if s[1] % level[0] == 0}, key=lambda s: (s[0], s[1]))
    every = level[0]
    while len(steps) > max(16, min(2048, CELLS // n)):
        every *= 2
        steps = [s for s in steps if s[1] % every == 0]
    return steps, every


def compare_work(loader, job) -> dict:
    """The work of the ranks that hold up the others, by kind, beside a rank in the middle: the same work slower, or more of it?"""
    d = job["devices"]
    if len(d) < 2:
        return {}
    middle = sorted(d, key=lambda x: (x["compute"], x["rank"]))[(len(d) - 1) // 2]["rank"]
    late = [x["rank"] for x in sorted(d, key=lambda x: -x["caused"])[:4] if x["caused"] > 0 and x["rank"] != middle]
    base, out = loader.get(middle).doc["work"], {}
    for r in late:
        rows = []
        for name, w in loader.get(r).doc["work"].items():
            if name in base:
                rows.append([name, w["count"], base[name]["count"], w["total"] / w["count"], base[name]["total"] / base[name]["count"], w["total"]])
        out[str(r)] = sorted(rows, key=lambda x: -x[5])[:24]
    return {"middle": middle, "work": out}


def steady(job) -> dict:
    """The ranks whose own time is above the middle one's in most steps: one slow device, or all of a slow machine, where the last to arrive is another one of them each time. And what the
    steps would lose if none of them were slow: down to the longest own time among the rest."""
    cols, n = len(job["columns"]["steps"]), len(job["devices"])
    if cols < 3 or n < 3:
        return {}
    own = array("f", job["grid"]["own"])
    length = {(s[0], s[1]): s[10] / 1e3 for s in job["steps"]}
    long, seen, middles, usual = [0] * n, [0] * n, [], []
    for c in range(cols):
        v = own[c::cols]
        some = sorted(x for x in v if x == x)
        if not some:
            middles.append(None)
            continue
        mid = some[(len(some) - 1) // 2]
        spread = 1.4826 * sorted(abs(x - mid) for x in some)[(len(some) - 1) // 2]
        usual.append([job["columns"]["loops"][c], job["columns"]["steps"][c], mid * 1e3, spread * 1e3])
        limit = mid + 0.02 * length[job["columns"]["loops"][c], job["columns"]["steps"][c]]
        middles.append(limit)
        for i, x in enumerate(v):
            if x == x:
                seen[i] += 1
                long[i] += x > limit
    slow = {i for i in range(n) if seen[i] >= 3 and long[i] >= 0.7 * seen[i]}
    if not slow:
        return {"ranks": [], "without": 0.0, "usual": usual}
    lost = total = 0.0
    for c in range(cols):
        if middles[c] is None:
            continue
        rest = max((x for i, x in enumerate(own[c::cols]) if x == x and i not in slow), default=0.0)
        t = length[job["columns"]["loops"][c], job["columns"]["steps"][c]]
        total += t
        lost += max(0.0, t - rest)
    return {"ranks": [job["devices"][i]["rank"] for i in sorted(slow)], "without": lost / (total or 1), "usual": usual}


def segments(loader, clocks, job) -> dict:
    """The timeline of the ranks that matter, for the step in which the others waited longest: what each did, piece by piece, on the one clock."""
    d = job["devices"]
    steps = [s for s in job["steps"] if s[9] > 0 and s[1] % job["level"][0] == 0]
    if not steps:
        return {}
    worst = max(steps, key=lambda s: (s[6] - s[5] / s[9], -s[1]))
    who = []
    for r in [worst[7], *[x["rank"] for x in sorted(d, key=lambda x: -x["caused"])[:3]], *[r for r, _ in job["chain"]["saves"][:3]], job["compare"].get("middle"), *[x["rank"] for x in sorted(d, key=lambda x: -x["wait"])[:2]]]:
        if r is not None and r >= 0 and r not in who:
            who.append(r)
    return {"loop": worst[0], "step": worst[1], "ranks": [timeline(loader, clocks, r, worst[0], worst[1]) for r in who[:8]]}


def timeline(loader, clocks, rank, loop, step, most=400) -> dict:
    """One rank's step from its summary, on the one clock: ["comm", start, end, operation, share nothing hid, bytes], and ["between", start, end, "", {what: ns}], where the order inside
    a piece isn't kept."""
    p = loader.get(rank)
    s = next((s for s in p.steps if p.doc["loops"][s[0]] == loop and s[1] == step), None)
    if s is None:
        return {"rank": rank, "pieces": []}
    put = lambda t: clocks.one(rank, t + p.zero)            # noqa: E731
    rows = [r for r in p.rows if (r[2], r[3]) == (s[0], s[1])]
    cut = sorted((r[6] for r in rows), reverse=True)[most] if len(rows) > most else -1
    out, last = [], s[2]
    for r in rows:
        if r[6] <= cut:
            continue
        if r[5] > last:
            out.append(["between", put(last), put(r[5]), "", dict(zip(("compute", "input", "host", "copy"), r[10:14]))])
        out.append(["comm", put(r[5]), put(r[5] + r[6]), p.doc["ops"][r[1]], r[7] / r[6] if r[6] else 0, r[8]])
        last = max(last, r[5] + r[6])
    if s[3] > last:
        out.append(["between", put(last), put(s[3]), "", {k: max(0, s[c] - sum(r[n] for r in rows)) for k, c, n in (("compute", 4, 10), ("input", 7, 11), ("host", 8, 12), ("copy", 6, 13))}])
    return {"rank": rank, "pieces": out, "error": clocks.error(rank), "cut": max(0, len(rows) - most), "start": put(s[2]), "end": put(s[3]), "split": dict(zip(one.KINDS, s[4:10]))}


def gather(paths, folder, jobs=1, say=lambda s: None) -> tuple:
    """Recordings and summaries -> summaries only. A recording is summarised into `folder` unless that was done since it changed, by this same code."""
    files, bad, todo = [], [], []
    for p in paths:
        if p.suffix == ".jobpart":
            files.append(str(p))
            continue
        have = [f for f in (folder / f"{p.name}.jobpart", *sorted(folder.glob(p.name.replace("[", "[[]") + ".*.jobpart"))) if f.is_file()]
        if have and min(f.stat().st_mtime for f in have) >= p.stat().st_mtime and all((d := json.loads(f.read_bytes())).get("format") == one.FORMAT and d.get("reader") == one.READER for f in have):
            files += map(str, have)
        else:
            todo.append((str(p), str(folder)))
    if todo:
        folder.mkdir(parents=True, exist_ok=True)
        with workers(min(jobs, len(todo))) as run:
            for i, (path, made, why) in enumerate(run(one.one, todo), 1):
                files += made
                bad += [why] if why else []
                say(f"Read {i} of {len(todo)}: {Path(path).name}")
    return files, bad


def cores() -> int:
    return max(1, (os.cpu_count() or 2) - 2)
