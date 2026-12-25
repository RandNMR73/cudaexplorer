"""A timeline as the page draws it: which lane each worker is in, the stages, what ended each wait, and the chain that set the run's length.

The reading and the reasoning are perf/backends/trace's, so this page, `explorer.py why` and `explorer.py timeline` can't disagree.
"""
from __future__ import annotations

import bisect
import re
import statistics
import sys
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
for at in (ROOT / "perf", ROOT / "perf/backends/trace"):
    if str(at) not in sys.path:
        sys.path.append(str(at))
import trace_read  # noqa: E402
import trace_stages  # noqa: E402
from trace_read import GAP, WAIT, WORK, NotATrace, Trace  # noqa: E402

STATES = {WORK: 0, WAIT: 1, GAP: 2}
MOST_DRAWN = 400_000
BUSY = {None, "compute", "scalar", "divergence", "divide", "overhead", "transfer"}        # with any other cause a unit in a saved answer stood still


class Refused(Exception):
    """It can't be shown, and the text says why."""


def natural(name):
    return [int(x) if x.isdigit() else x for x in re.split(r"(\d+)", name)]


def from_record(kept) -> Trace:
    """A saved answer of any backend that kept its spans."""
    rec = kept["record"]
    if not rec.get("spans"):
        raise Refused("This saved answer has no timeline: it says how much time each cause took, not when.")
    parent = {u["id"]: u for u in rec["units"]}
    workers, spans = {}, []
    for s in rec["spans"]:
        u = parent[s["unit"]]
        workers[s["unit"]] = u["parent"] or s["unit"]
        name = "" if s["name"] == trace_stages.BETWEEN else s["name"]
        spans.append((s["unit"], name, s["start"], s["end"], WAIT if s["cause"] not in BUSY or name.lower().startswith("waiting") else WORK if name else GAP))
    known, one = rec.get("timeline") or {}, parent[rec["spans"][0]["unit"]]
    kind = one["kind"]
    place = parent[one["parent"]]["kind"] if one["parent"] else kind
    caveats = list(rec["caveats"])
    if not known:
        caveats.insert(0, "This answer doesn't say whether every unit is in its timeline, so what the run waited for isn't worked out.")
    return Trace(rec["target"]["name"], rec["subject"]["function"], workers, spans, kind, place, detail=rec["target"]["detail"],
                 aligned=known.get("aligned", True), complete=known.get("complete", False), caveats=caveats)


class View:
    """One timeline that is open. Times in it are nanoseconds from the run's start."""

    def __init__(self, trace: Trace, title: str, *, made=False, answer=None, source="recorded"):
        self.trace, self.title, self.made, self.source = trace, title, made, source
        self.segs = trace_stages.segments(trace)
        self.places = trace_stages.per_place(trace, self.segs)
        self.rows = trace_stages.stages(trace, self.segs, self.places)
        self.index = {r["path"]: i for i, r in enumerate(self.rows)}
        self.releases = trace_stages.Releases(trace, self.segs)
        self.whole = trace.aligned and trace.complete
        self.chain = trace_stages.chain(trace, self.segs, self.releases) if self.whole else None
        self.answer = answer or self.say()
        self.names = sorted(self.segs, key=lambda w: (natural(trace.workers[w]), self.segs[w][0][0], natural(w)))
        self.number = {w: i for i, w in enumerate(self.names)}

    def name(self, path):
        return self.rows[self.index[path]]["name"] if path in self.index else ""

    def caused(self) -> dict:
        """path -> how much of the run others stood still for it, averaged over the places. Waiting is recorded in the stage where a worker stood, which after a
        barrier is often the next one. Here each wait goes to the stage that the worker which ended it was working in meanwhile, and the time a place stood
        empty after its last worker goes to what the last place to finish still did."""
        if not self.whole:
            return {}
        t, out = self.trace, defaultdict(float)

        def blame(w, a, b, last):
            """{path: part of a..b} by what worker w worked on then; what is left over goes to the piece it ended with."""
            got = defaultdict(float)
            for c, d, path, state in self.segs[w]:
                if state == WORK and d > a and c < b:
                    got[path] += (min(b, d) - max(a, c)) / (b - a)
            got[last] += max(0.0, 1 - sum(got.values()))
            return got
        went = {p: defaultdict(lambda: defaultdict(float)) for p in self.places}        # place -> the stage it waited in -> the stage that caused it: seconds
        for w, ss in self.segs.items():
            for a, b, path, state in ss:
                if state == WAIT and b > a:
                    got = self.releases.of(w, a, b)
                    if got:
                        x, k = got[1][0]
                        for p, part in blame(x, a, got[0], self.segs[x][k][2]).items():
                            went[t.workers[w]][path][p] += part * (got[0] - a)
                        went[t.workers[w]][path][path] += b - got[0]
                    else:
                        went[t.workers[w]][path][path] += b - a
        end = max(self.segs, key=lambda w: self.segs[w][-1][1])
        for place, got in self.places.items():
            for (state, path), v in got.items():
                if state == WAIT and v > 0:
                    of = went[place][path]
                    for p, x in of.items():
                        out[p] += v * x / sum(of.values())
                elif state == "after" and v > 0:
                    for p, x in blame(end, t.length - v, t.length, self.segs[end][-1][2]).items():
                        out[p] += v * x
        return {p: v / len(self.places) / t.length for p, v in out.items()}

    def by_stage(self) -> list[dict]:
        """The chain's time by stage and state, the most first."""
        got = defaultdict(float)
        for s in self.chain:
            got[s["path"], s["state"]] += s["end"] - s["start"]
        return [{"stage": self.name(p), "state": k, "ns": v * 1e9, "share": v / self.trace.length} for (p, k), v in sorted(got.items(), key=lambda x: (-round(x[1] / self.trace.length, 3), self.index.get(x[0][0], -1)))]

    def say(self) -> str:
        """What set the run's length, in one or two sentences."""
        t = self.trace
        if not self.whole:
            why = f"each {t.place}'s times count from its own start" if not t.aligned else f"not every {t.kind} of the run is in the file"
            return f"What set the run's length can't be told: {why}."
        rows = self.by_stage()
        work = [r for r in rows if r["state"] == WORK]
        idle = sum(r["share"] for r in rows if r["state"] != WORK)
        said = f"The run took {span(t.length * 1e9)}. "
        each = lambda *k: sum(v for g in self.places.values() for (s, _), v in g.items() if s in k) / len(self.places) / t.length       # noqa: E731
        waited, alone = each(WAIT, "after"), True
        if len(self.places) > 1 and waited >= 0.3:                   # then the waiting is the news, not what the chain worked on
            held = sorted(self.caused().items(), key=lambda x: (-round(x[1], 3), self.index.get(x[0], -1)))
            held = [(p, v) for p, v in held if p in self.index]
            done = " or already done" if each("after") >= 0.05 else ""
            said += f"The average {t.place} was working {each(WORK):.0%} of the time and waiting for others{done} {waited:.0%} of it. "
            if held and held[0][1] >= 0.02:
                alone = len(held) < 3 or held[0][1] >= 1.5 * held[2][1]
                said += f"They waited the most for {self.name(held[0][0])}, {held[0][1]:.0%} of the run" + (". " if alone else ", but no stage stands out: in each one the others wait for its slowest worker. ")
        if len(work) > 2 and work[0]["share"] < 0.2 and work[0]["share"] < 1.5 * work[2]["share"]:
            said += f"The chain that set its length runs through {len({r['stage'] for r in work})} stages" + (f", and none of them stands out: the largest, {work[0]['stage']}, is {work[0]['share']:.0%}" if alone else "")
        elif work:
            said += f"Of the chain that set its length, {work[0]['share']:.0%} was work in {work[0]['stage']}"
            said += f" and {work[1]['share']:.0%} in {work[1]['stage']}" if len(work) > 1 and work[1]["share"] >= 0.05 else ""
        said += f"; for {idle:.0%} of it nothing on the chain was working." if idle >= 0.01 and work else "." if work else f"No {t.kind} was working on the chain that set its length."
        if len(self.places) > 1 and waited < 0.3:
            said += f" The average {t.place} was working {each(WORK):.0%} of the time."
        return said

    def lanes(self) -> list[dict]:
        """place -> lanes. Workers that never ran at once share a lane, so a place has as many lanes as it had workers at once."""
        out = []
        for place in sorted(self.places, key=natural):
            lanes = []
            for w in (n for n in self.names if self.trace.workers[n] == place):
                a, b = self.segs[w][0][0], self.segs[w][-1][1]
                lane = next((x for x in lanes if x["end"] <= a), None)
                if not lane:
                    lanes.append(lane := {"end": 0.0, "workers": []})
                lane["workers"].append(w)
                lane["end"] = b
            out.append((place, [x["workers"] for x in lanes]))
        return out

    def page(self) -> dict:
        t, total = self.trace, self.trace.length
        number = sum(len(s) for s in self.segs.values())
        cut = 0.0
        if number > MOST_DRAWN:
            cut = sorted((b - a for ss in self.segs.values() for a, b, _, _ in ss), reverse=True)[MOST_DRAWN]
        places = []
        for place, lanes in self.lanes():
            drawn = []
            for workers in lanes:
                flat = []
                for w in workers:
                    for i, (a, b, path, state) in enumerate(self.segs[w]):
                        if b - a > cut:
                            flat += [round(a * 1e9, 3), round(b * 1e9, 3), self.index.get(path, -1), STATES[state], self.number[w], i]
                drawn.append(flat)
            got = self.places[place]
            of = lambda *k: sum(v for (s, _), v in got.items() if s in k) / total       # noqa: B023,E731
            places.append({"name": place, "lanes": drawn, "work": of(WORK), "wait": of(WAIT), "gap": of(GAP, "before", "after", "empty"),
                           "first": got["before", ()] * 1e9, "last": (total - got["after", ()]) * 1e9, "workers": sum(map(len, lanes))})
        size = defaultdict(list)
        for w, spans in trace_stages.paths(t).items():
            stood = defaultdict(list)                       # path -> [(end of a wait in it, all waited in it by then)]: a piece took what it worked, not what it waited
            for a, b, path, state in self.segs[w]:
                if state == WAIT:
                    for k in range(1, len(path) + 1):
                        stood[path[:k]].append((b, (stood[path[:k]] or [(0, 0.0)])[-1][1] + b - a))
            for a, b, path, state in spans:
                if state == WORK and path in self.index:
                    ends = stood.get(path) or []
                    by = lambda x: (ends[bisect.bisect_right(ends, (x + 1e-15, float("inf"))) - 1][1] if ends and ends[0][0] <= x + 1e-15 else 0.0)       # noqa: B023,E731
                    size[path].append((b - a - by(b) + by(a), a, w))
        stages, caused = [], self.caused()
        # a process that lived for a moment says nothing about the rest of the run: shares are then of the time the processes were there
        there = 0.0 if t.place != "process" else sum(1 - (g["before", ()] + g["after", ()]) / total for g in self.places.values()) / len(self.places)
        scale = 1 / there if there else 1.0
        for r in self.rows:
            each = size.get(r["path"], [])
            wait = next((c["share"] for c in r["causes"]), 0.0) * r["share"]
            held = sum(v for p, v in caused.items() if p[:len(r["path"])] == r["path"])
            most = max(each, default=None)
            stages.append({"name": r["name"], "parent": self.index.get(r["path"][:-1]), "share": min(1.0, r["share"] * scale), "wait": min(1.0, wait * scale), "work": min(1.0, (r["share"] - wait) * scale), "held": held if self.whole else None, "saves": r["saves"], "count": len(each),
                           "median": statistics.median(x[0] for x in each) * 1e9 if each else None,
                           "longest": {"ns": most[0] * 1e9, "start": most[1] * 1e9, "worker": self.number[most[2]]} if most else None})
        caveats = list(t.caveats)
        if cut:
            caveats.insert(0, f"Of {number:,} pieces, the {MOST_DRAWN:,} longest are drawn. The numbers use all of them.")
        return {"title": self.title, "tool": t.tool, "name": t.name, "machine": t.machine, "detail": t.detail, "made": self.made, "source": self.source, "ns": total * 1e9,
                "runs": [x * 1e9 for x in t.runs[:200]], "aligned": t.aligned, "complete": t.complete, "kind": t.kind, "place": t.place, "answer": self.answer,
                "stages": stages, "lived": bool(there), "workers": [{"name": w, "place": t.workers[w]} for w in self.names], "places": places, "waits": self.waits(40), "blockers": self.blockers(15),
                "chain": self.chain and {"by": self.by_stage(), "steps": [[self.number[s["worker"]], s["start"] * 1e9, s["end"] * 1e9, self.index.get(s["path"], -1),
                                                                           {**STATES, "before": 2}[s["state"]], s["by"]] for s in self.chain]},
                "caveats": caveats, "pieces": number}

    def waits(self, most) -> list[dict]:
        """The longest waits, each with what probably ended it."""
        got = [(b - a, w, i) for w, ss in self.segs.items() for i, (a, b, _, state) in enumerate(ss) if state == WAIT]
        return [self.wait(w, i) for _, w, i in sorted(got, key=lambda x: (-x[0], self.number[x[1]], x[2]))[:most]]

    def blockers(self, most) -> list[dict]:
        """The pieces of work that others waited for the longest: each wait's time, up to when it was probably ended, goes to the piece that ended
        it, shared equally when several finished at that moment. Only what the others waited while that piece still ran counts."""
        if not self.whole:
            return []
        held, who = defaultdict(float), defaultdict(int)
        for w, ss in self.segs.items():
            for a, b, _, state in ss:
                got = self.releases.of(w, a, b) if state == WAIT else None
                for x, k in got[1] if got else ():
                    held[x, k] += (got[0] - max(a, self.segs[x][k][0])) / len(got[1])
                    who[x, k] += 1
        size = defaultdict(list)
        for ss in self.segs.values():
            for a, b, path, state in ss:
                if state == WORK:
                    size[path].append(b - a)
        out = []
        for (x, k), v in sorted(held.items(), key=lambda t: (-t[1], self.number[t[0][0]], t[0][1]))[:most]:
            a, b, path, _ = self.segs[x][k]
            out.append({"worker": self.number[x], "piece": k, "stage": self.name(path), "start": a * 1e9, "end": b * 1e9, "held": v * 1e9, "waits": who[x, k],
                        "median": statistics.median(size[path]) * 1e9})
        return out

    def wait(self, w, i) -> dict:
        a, b, path, state = self.segs[w][i]
        out = {"worker": self.number[w], "piece": i, "start": a * 1e9, "end": b * 1e9, "stage": self.name(path), "by": [], "at": None, "others": 0}
        got = self.releases.of(w, a, b) if state == WAIT and self.whole else None
        if got:
            out["at"] = got[0] * 1e9
            out["others"] = max(0, len(got[1]) - 6)
            for x, k in got[1][:6]:
                c, d, p, _ = self.segs[x][k]
                out["by"].append({"worker": self.number[x], "piece": k, "stage": self.name(p), "start": c * 1e9, "end": d * 1e9})
        return out

    def piece(self, number, i) -> tuple[str, int]:
        if not (isinstance(number, int) and isinstance(i, int) and 0 <= number < len(self.names) and 0 <= i < len(self.segs[self.names[number]])):
            raise Refused("There is no such piece in this timeline.")
        return self.names[number], i


def span(ns) -> str:
    """A time to read: 12 ns, 3.4 µs, 1.25 ms, 2.1 s."""
    for unit, one in (("s", 1e9), ("ms", 1e6), ("µs", 1e3)):
        if ns >= one:
            return f"{ns / one:.3g} {unit}" if ns < 1000 * one else f"{ns / one:,.0f} {unit}"
    return f"{ns:.3g} ns"


def open_file(path, made=False) -> View:
    try:
        return View(trace_read.read(path), Path(path).name, made=made)
    except NotATrace as err:
        raise Refused(str(err)) from None


def open_record(kept) -> View:
    rec = kept["record"]
    sources = {s["source"] for s in rec.get("spans", [])}
    return View(from_record(kept), Path(rec["subject"]["file"]).name + (f":{rec['subject']['function']}" if rec["subject"]["function"] else ""), answer=rec["answer"],
                source=sources.pop() if len(sources) == 1 else "recorded")
