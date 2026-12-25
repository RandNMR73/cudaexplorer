"""What a timeline shows: the time in each stage, who waited, and which stage would shorten the run.

A timeline says when, not why: working time stays `unexplained` in the record, because nothing in it says what limited the work.
A place (an SM, a core, a thread) holds one worker or more. A stage is known by its path, the names of the stages it is inside and its own.
"""
from __future__ import annotations

import bisect
import hashlib
import re
import statistics
from collections import defaultdict
from pathlib import Path

from trace_read import GAP, WAIT, WORK, Trace

MOST_SPANS = 20_000
BETWEEN = "present, between stages"          # the name of a span that is in no stage
TRIED = 12          # stages the replay tries, the largest first


def paths(trace: Trace) -> dict:
    """worker -> [(start, end, path, state)], in the trace's order. A span is inside another on its worker when it lies within it."""
    by, live = defaultdict(list), defaultdict(list)
    for w, name, a, b, state in trace.spans:
        live[w] = [s for s in live[w] if s[1] > a]
        outer = next((s[2] for s in reversed(live[w]) if s[1] >= b), ())
        path = outer if not name or outer and outer[-1] == name else (*outer, name)
        by[w].append((a, b, path, state))
        live[w].append((a, b, path))
    return by


def segments(trace: Trace) -> dict:
    """worker -> [(start, end, path, state)] with no overlap: at each moment the span that started last counts. Time between spans is a GAP."""
    out = {}
    for w, spans in paths(trace).items():
        done, stack, now = [], [], spans[0][0]
        for at, s in [(s[0], s) for s in spans] + [(max(s[1] for s in spans), None)]:
            while now < at:
                while stack and stack[-1][1] <= now:
                    stack.pop()
                end = min(at, stack[-1][1]) if stack else at
                done.append((now, end, *(stack[-1][2:] if stack else ((), GAP))))
                now = end
            stack.append(s)
        out[w] = done
    return out


def per_place(trace: Trace, segs: dict) -> dict:
    """place -> {(state, path): seconds}. A moment goes to the stages being worked on, shared equally by the workers in them; to waiting only
    when no worker works; to a gap when they are all between stages; and to `before`, `after` or `empty` when the place has none."""
    edges = defaultdict(list)
    for w, ss in segs.items():
        for a, b, path, state in ss:
            edges[trace.workers[w]] += [(a, 1, state, path), (b, -1, state, path)]
    out = {}
    for place, es in edges.items():
        es.sort(key=lambda e: e[0])
        got, live, now = defaultdict(float), {WORK: defaultdict(int), WAIT: defaultdict(int), GAP: defaultdict(int)}, es[0][0]
        got["before", ()] = now
        for t, d, state, path in es:
            if t > now:
                on = next((s for s in (WORK, WAIT, GAP) if live[s]), None)
                if on is None:
                    got["empty", ()] += t - now
                else:
                    n = sum(live[on].values())
                    for p, k in live[on].items():
                        got[on, p] += (t - now) * k / n
                now = t
            live[state][path] += d
            if not live[state][path]:
                del live[state][path]
        got["after", ()] = trace.length - now
        out[place] = dict(got)
    return out


def in_order(trace: Trace, segs: dict) -> tuple[list, dict]:
    """What `replay` needs and every replay of one run shares: its segments by when they end, and who each worker took its place over from."""
    rows, left = [], defaultdict(list)
    for w, ss in segs.items():
        rows += [(b, state == WAIT, w, i, a, path, state) for i, (a, b, path, state) in enumerate(ss)]
        left[trace.workers[w]].append((ss[-1][1], w))
    rows.sort(key=lambda r: r[:4])
    return rows, {w: max((x for x in left[trace.workers[w]] if x[0] <= ss[0][0] and x[1] != w), default=None) for w, ss in segs.items()}


def replay(trace: Trace, segs: dict, stage: tuple | None, factor: float, wide: bool, ready=None) -> float:
    """How long the run would take if the work in `stage`, and in what is inside it, took `factor` of its time.

    Who released whom isn't read from the file. A wait is taken to end when the last other worker to finish a piece of work before it did so
    (`wide` false), or when every piece of work that had finished by then has (`wide` true, as at a barrier for everyone). A wait during
    which nobody finished anything keeps its length. A worker that took over a place starts when the one before it has left.
    """
    rows, begin = ready or in_order(trace, segs)
    new, most, last, before = {}, 0.0, (0.0, []), (0.0, [])
    for b, waits, w, i, a, path, state in rows:
        if i:
            start = new[w]
        else:
            start = new[begin[w][1]] + a - begin[w][0] if begin[w] else a
        end = start + (b - a) * (factor if state == WORK and stage and path[:len(stage)] == stage else 1)
        if waits:
            by, freed = [n for x, n in last[1] if x != w], last[0]
            if not by:
                by, freed = [n for x, n in before[1] if x != w], before[0]
            if by and freed > a:
                end = max(start, (most if wide else max(by)) + b - freed)
        new[w] = end
        if state == WORK:
            most = max(most, end)
            if b != last[0]:
                before, last = last, (b, [])
            last[1].append((w, end))
    return max(new.values())


class Releases:
    """What probably ended each wait: the last work another worker finished during it. The file doesn't say, so this is a guess from the times,
    the same one `replay` makes when it isn't `wide`."""

    def __init__(self, trace: Trace, segs: dict):
        self.trace, self.segs = trace, segs
        self.ends = sorted((b, w, i) for w, ss in segs.items() for i, (_, b, _, state) in enumerate(ss) if state == WORK)
        self.times = [e[0] for e in self.ends]
        self.left = defaultdict(list)
        for w, ss in segs.items():
            self.left[trace.workers[w]].append((ss[-1][1], w))

    def of(self, w, a, b) -> tuple[float, list] | None:
        """(when, [(worker, its segment)]) for a wait of worker w from a to b, or None when nobody else finished anything during it."""
        i = bisect.bisect_right(self.times, b)
        got = []
        while i and self.ends[i - 1][0] > a and (not got or self.ends[i - 1][0] == got[0][0]):
            i -= 1
            if self.ends[i][1] != w:
                got.append(self.ends[i])
        return (got[0][0], [(x, k) for _, x, k in reversed(got)]) if got else None

    def before(self, w):
        """The worker that had w's place before it, as (when it left, its name), or None."""
        start = self.segs[w][0][0]
        return max((x for x in self.left[self.trace.workers[w]] if x[0] <= start and x[1] != w), default=None)


def caused(trace: Trace, segs: dict, places: dict, releases: Releases) -> dict:
    """path -> how much of the run others stood still for it, averaged over the places. Waiting is recorded in the stage where a worker stood, which after a
    barrier is often the next one. Here each wait goes to the stage that the worker which ended it was working in meanwhile, and the time a place stood
    empty after its last worker goes to what the last place to finish still did. Only for a trace whose places share a clock and that holds them all."""
    out = defaultdict(float)

    def blame(w, a, b, last):
        """{path: part of a..b} by what worker w worked on then; what is left over goes to the piece it ended with."""
        got = defaultdict(float)
        for c, d, path, state in segs[w]:
            if state == WORK and d > a and c < b:
                got[path] += (min(b, d) - max(a, c)) / (b - a)
        got[last] += max(0.0, 1 - sum(got.values()))
        return got
    went = {p: defaultdict(lambda: defaultdict(float)) for p in places}        # place -> the stage it waited in -> the stage that caused it: seconds
    for w, ss in segs.items():
        for a, b, path, state in ss:
            if state == WAIT and b > a:
                got = releases.of(w, a, b)
                if got:
                    x, k = got[1][0]
                    for p, part in blame(x, a, got[0], segs[x][k][2]).items():
                        went[trace.workers[w]][path][p] += part * (got[0] - a)
                    went[trace.workers[w]][path][path] += b - got[0]
                else:
                    went[trace.workers[w]][path][path] += b - a
    end = max(segs, key=lambda w: segs[w][-1][1])
    for place, got in places.items():
        for (state, path), v in got.items():
            if state == WAIT and v > 0:
                of = went[place][path]
                for p, x in of.items():
                    out[p] += v * x / sum(of.values())
            elif state == "after" and v > 0:
                for p, x in blame(end, trace.length - v, trace.length, segs[end][-1][2]).items():
                    out[p] += v * x
    return {p: v / len(places) / trace.length for p, v in out.items()}


def waited_for(held: dict, rows: list) -> list:
    """`caused` as [(path, share)] for the stages in `rows`, the most waited for first."""
    at = {r["path"]: i for i, r in enumerate(rows)}
    return sorted(((p, v) for p, v in held.items() if p in at), key=lambda x: (-round(x[1], 3), at[x[0]]))


def chain(trace: Trace, segs: dict, releases: Releases) -> list[dict]:
    """The work and waits that made the run as long as it was, from its start to its end without a hole: from the last worker to finish back in
    time, and at each wait on to the worker that probably ended it. Steps are {worker, start, end, path, state, by}; `by` says why the chain
    went on to this worker: `last`, `same`, `released` or `replaced`. Only for a trace whose places share a clock and that holds them all."""
    w = max(segs, key=lambda x: (segs[x][-1][1], x))
    i, t, by, out = len(segs[w]) - 1, segs[w][-1][1], "last", []

    def step(a, path, state):
        if t > a:
            out.append({"worker": w, "start": a, "end": t, "path": path, "state": state, "by": by})
    while t > 0:
        if i < 0:
            left = releases.before(w)
            step(left[0] if left else 0.0, (), "before")
            if not left:
                break
            t, w, by = left[0], left[1], "replaced"
            i = len(segs[w]) - 1
            continue
        a, _, path, state = segs[w][i]
        got = releases.of(w, a, t) if state == WAIT else None
        if got:
            step(got[0], path, state)
            t, (w, i), by = got[0], got[1][0], "released"
        else:
            step(a, path, state)
            t, i, by = a, i - 1, "same"
    return out[::-1]


def stages(trace: Trace, segs: dict, places: dict) -> list[dict]:
    """The record's stages, an outer one before what is inside it. A share is of the whole run, averaged over the places in the file."""
    n, total, own = len(places), trace.length, defaultdict(lambda: [0.0, 0.0])
    for got in places.values():
        for (state, path), v in got.items():
            if path and state in (WORK, WAIT):
                for k in range(1, len(path) + 1):
                    own[path[:k]][state == WAIT] += v / n / total
    leaf = defaultdict(int)
    for path in own:
        leaf[path[-1]] += 1
    name = {p: p[-1] if leaf[p[-1]] == 1 else " > ".join(p) for p in own}
    out = []
    for path in sorted(own, key=lambda p: [(-round(sum(own[p[:k]]), 3), [(not x.isdigit(), int(x) if x.isdigit() else 0, x) for x in re.split(r"(\d+)", p[k - 1])]) for k in range(1, len(p) + 1)]):
        work, wait = own[path]
        share = min(1.0, work + wait)
        out.append({"name": name[path], "parent": name.get(path[:-1]), "share": share, "limit": None, "bytes": None, "saves": None, "source": "recorded",
                    "causes": [{"id": "sync", "share": min(1.0, wait / share)}] if wait > 0 else [], "path": path})
    if trace.aligned and trace.complete:
        ready = in_order(trace, segs)
        for s in sorted(out, key=lambda s: -s["share"])[:TRIED]:
            saved = [min(1.0, max(0.0, 1 - replay(trace, segs, s["path"], 0.5, wide, ready) / total)) for wide in (False, True)]
            s["saves"] = {"low": min(saved), "high": max(saved), "source": "modelled"}
    return out


def kept_spans(trace: Trace, source="recorded") -> tuple[list[dict], list[str]]:
    """The record's spans, and what to say when some were left out."""
    spans, said = trace.spans, []
    if len(spans) > MOST_SPANS:
        keep = sorted(sorted(range(len(spans)), key=lambda i: spans[i][2] - spans[i][3])[:MOST_SPANS])
        said = [f"Of {len(spans):,} spans only the {MOST_SPANS:,} longest are kept here. The shares use all of them."]
        spans = [spans[i] for i in keep]
    return [{"unit": w, "name": name or BETWEEN, "start": a, "end": b, "cause": "sync" if state == WAIT else None, "source": source} for w, name, a, b, state in spans], said


def explain(trace: Trace, path) -> dict:
    segs = segments(trace)
    places = per_place(trace, segs)
    rows, n, total = stages(trace, segs, places), len(places), trace.length
    place, many = trace.place, trace.place if len(places) == 1 else trace.place + ("es" if trace.place.endswith("s") else "s")

    def share(*states):
        return sum(v for g in places.values() for (state, _), v in g.items() if state in states) / n / total

    def own(stage, state, where=None):
        got = [places[where]] if where else places.values()
        return sum(g.get((state, stage), 0.0) for g in got) / len(got) / total
    waits, late, early, work, gaps = share(WAIT), share("before"), share("after", "empty"), share(WORK), share(GAP)
    whole = trace.aligned and trace.complete
    # the others also wait at the end for as long as the last to finish was later to start than they were
    last = min(places.values(), key=lambda g: g["after", ()])
    tail = sum(min(g["after", ()], max(0.0, last["before", ()] - g["before", ()])) for g in places.values()) / n / total
    late, early = late + tail, early - tail
    causes = []
    if waits > 0:
        held = waited_for(caused(trace, segs, places, Releases(trace, segs)), rows) if whole else []
        if held:                # the stage they waited for, which after a barrier isn't the one the wait is recorded in
            where = f". They stood still the most for {next(r['name'] for r in rows if r['path'] == held[0][0])}, {held[0][1]:.1%} of the run counting the time they were already done"
        else:
            most = max(rows, key=lambda r: own(r["path"], WAIT))
            where = f", the largest part recorded in {most['name']} ({own(most['path'], WAIT):.1%} of the run), and the file doesn't show which stage caused it"
        causes.append({"id": "sync", "share": waits, "source": "recorded", "evidence": f"for this part of the run every {trace.kind} in the {place} was in "
                       f"a wait, averaged over {n} {many}{where}"})
    if whole and early > 1e-9:
        causes.append({"id": "imbalance", "share": early, "source": "recorded", "detail": f"{many} with nothing left to do",
                       "evidence": f"averaged over {n} {many}, the time a {place} stood empty after its first {trace.kind} began"})
    if whole and late > 1e-9:
        causes.append({"id": "launch", "share": late, "source": "recorded",
                       "evidence": f"averaged over {n} {many}, the time before the {place}'s first {trace.kind} began, and the time spent "
                       f"waiting at the end for the last {place} because it started later"})
    causes.sort(key=lambda c: -c["share"])
    busy = {p: share_of(g, WORK) / total for p, g in places.items()}
    everyone = sum(busy.values()) or 1.0
    units = [{"id": p, "kind": place, "parent": None, "busy": min(1.0, busy[p]), "share": busy[p] / everyone, "source": "recorded",
              "causes": [{"id": "sync", "share": min(1.0, share_of(places[p], WAIT) / total)}] if share_of(places[p], WAIT) else []}
             for p in sorted(places, key=lambda s: ([int(x) for x in s.split() if x.isdigit()], s))]
    lone = {w: sum(b - a for a, b, _, s in ss if s == WORK) for w, ss in segs.items()}
    everyone = sum(lone.values()) or 1.0
    units += [{"id": w, "kind": trace.kind, "parent": trace.workers[w], "busy": min(1.0, lone[w] / total), "share": lone[w] / everyone, "causes": [],
               "source": "recorded"} for w in segs if w not in places]
    caveats = [f"This timeline was saved earlier ({trace.tool}). Nothing was run" + ("." if trace.machine else ", and the file doesn't name the machine it came from."),
               "It says when each stage ran, not why it took that long: time spent working is under unexplained.",
               "Taking the stamps costs time itself, and the file doesn't say how much.", *trace.caveats]
    if whole:
        caveats.append("Who released each wait isn't read from the file. What a faster stage would save is worked out twice, as if the last to finish before "
                       "the wait released it and as if everyone who had finished did. The range is those two answers.")
    spans, dropped = kept_spans(trace)
    caveats += dropped
    path = Path(path)
    lead = max(rows, key=lambda r: own(r["path"], WORK), default=None)
    said = f"The {many} spent {work:.0%} of the time working" + (f", {'most of it' if own(lead['path'], WORK) >= work / 2 else 'the largest part'} in {lead['name']} ({own(lead['path'], WORK):.0%})" if lead else "")
    said += f", {waits:.0%} waiting" if any(s[4] == WAIT for s in trace.spans) else " (it marks no waits)"
    said += f" and {gaps:.0%} between stages" if gaps >= 0.005 else ""
    # of an outer stage and one inside it that save the same, the inner one says more
    best = max((r for r in rows if r["saves"]), key=lambda r: (round(r["saves"]["low"] + r["saves"]["high"], 6), len(r["path"])), default=None)
    if best and best["saves"]["high"] >= 0.01:
        lo, hi = (f"{best['saves'][k]:.0%}" for k in ("low", "high"))
        said += f"; making {best['name']} twice as fast would shorten the run the most, by {lo}" + (f" to {hi}" if lo != hi else "") + " (modelled)"
    advice = []
    if whole and n > 2:
        ends = {p: total - g["after", ()] for p, g in places.items()}
        slow = max(ends, key=ends.get)
        behind = (ends[slow] - statistics.median(ends.values())) / total
        if behind >= 0.05 and rows:
            over = max(rows, key=lambda r: own(r["path"], WORK, slow) - own(r["path"], WORK))["name"]
            said += f"; {slow} finished {behind:.0%} of the run after the middle {place}, with the most extra time in {over}"
            advice.append({"cause": "imbalance", "try": f"Give {slow} less of {over}, or split that work into smaller pieces shared by every {place}.",
                           "predicted": {"low": max(0.0, 1 - behind), "high": 1.0},
                           "why": f"The run lasts until its last {place} is done, and {slow} ran on alone for part of it."})
    for s in rows:
        del s["path"]
    return {"format": 1, "backend": "trace",
            "target": {"name": trace.machine or "a machine the timeline doesn't name", "detail": ", ".join(x for x in (trace.tool, trace.detail) if x)},
            "subject": {"file": path.name, "function": trace.name, "digest": hashlib.sha256(path.read_bytes()).hexdigest()},
            "workload": {"inputs": "whatever the recorded run used", "generated": False},
            "metric": {"name": "time of one run" if whole else "time the timeline covers", "unit": "ms", "value": total * 1e3, "low": min(*trace.runs, total) * 1e3,
                       "high": max(*trace.runs, total) * 1e3, "samples": len(trace.runs), "source": "recorded"},
            "limit": None, "causes": causes, "unexplained": min(1.0, max(0.0, 1 - sum(c["share"] for c in causes))), "units": units, "moves": [],
            "spans": spans, "timeline": {"aligned": trace.aligned, "complete": trace.complete},
            "stages": rows, "lines": [], "advice": advice, "caveats": caveats, "answer": said + "."}


def share_of(got, state):
    return sum(v for (s, _), v in got.items() if s == state)
