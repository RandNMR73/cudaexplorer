"""Whose line a wait was for, where one thread waits for many: the event loop of Node, and Go's goroutines."""
from __future__ import annotations

import ctypes
import json
from bisect import bisect_left
from pathlib import Path

ASKS = ("FETCH", "HTTPCLIENTREQUEST", "HTTP2")          # these say who asked; a connection may have been opened by an earlier line
LATE = ("TickObject", "Microtask", "Immediate")         # what runs because of the answer, so the last resort
OURS = str(Path(__file__).resolve().parent / "watch.cjs")


def drift() -> float:
    """Node counts the time the Mac slept since it started and our library doesn't: the difference, in seconds.
    The two clocks can't be read at once, and on a busy Mac milliseconds can pass in between. So one is read on both sides of the other, and the closest pair of many counts."""
    c = ctypes.CDLL(None)
    awake, all_ = c.mach_absolute_time, c.mach_continuous_time
    awake.restype = all_.restype = ctypes.c_uint64
    apart = min(((b - a, x - (a + b) / 2) for a, x, b in ((awake(), all_(), awake()) for _ in range(50))))[1]
    return apart * 125 / 3 * 1e-9


def place(p, native, *lines) -> int:
    """A stack of ours with lines (file, line, function) in it, the innermost first, in the shape Python's lines have."""
    codes = []
    for file, line, name in lines:
        codes.append(hash((file, line, name)) & (1 << 62) - 1)
        p.codes[codes[-1]] = (file, name, line, b"", 0)
    key = hash((native, *codes)) & (1 << 63) - 1
    p.stacks[key] = (native, tuple((c, 0) for c in codes))
    return key


def objects(head, sampled) -> list:
    """V8's tree of what is held as [(lines, bytes, variance)], the innermost line first."""
    out, todo = [], [(head, ())]
    while todo:
        n, above = todo.pop()
        f = n["callFrame"]
        mine = above
        if f["functionName"] != "(root)" and spot(f) != OURS:
            mine = ((spot(f), f["lineNumber"] + 1, f["functionName"] or "(top of the file)"), *above)
        size = n["selfSize"]
        if size and mine:
            out.append((mine, size, size * sampled))        # as many hits as gaps fit in it, each worth one gap
        todo += [(c, mine) for c in n["children"]]
    return out


def spot(f) -> str:
    return f["url"][7:] if f["url"].startswith("file://") else f["url"]


def node(processes, folder) -> None:
    """Give the samples and waits of Node's main thread their JavaScript lines."""
    apart = drift()
    for f in Path(folder).glob("*.js.json"):
        try:
            got = json.loads(f.read_text())
        except ValueError:                              # it was stopped while it wrote
            continue
        start, end = got["start"] * 1e-9 - apart, got["end"] * 1e-9 - apart
        p = next((p for p in processes if p.pid == got["pid"] and p.loaded <= start <= (p.ended or p.last)), None)
        if not p:
            continue
        p.ours += [(start, got["ready"] * 1e-9 - apart), (end, p.ended or p.last), *((a * 1e-9 - apart, b * 1e-9 - apart) for a, b in got.get("pauses", ()))]
        wakes = [(w[0] * 1e-9 - apart, *w[1:]) for w in got["wakes"]]
        lines = Profile(got["profile"]) if got["profile"] else None
        p.jsheap = [(t * 1e-9 - apart, objects(head, got["sampled"])) for t, head in got.get("heaps", ())]
        calls = p.calls.get(p.main, [])
        asked = None                                    # the line of the call after this one, when that one goes on with the same wait
        for i, c in reversed(list(enumerate(calls))):
            waits = p.kinds[c.kind] in ("kevent", "poll", "select")
            native = p.stacks.get(c.stack, ((),))[0]
            until = calls[i + 1].t0 if i + 1 < len(calls) else end
            some = [w for w in wakes[bisect_left(wakes, (c.t1 - 2e-5,)):][:16] if w[0] <= min(until, c.t1 + 0.05)] if waits else []
            again = asked if waits and not some and (c.why == 1 or c.errno == 4) and until - c.t1 < 0.05 else None      # woken a little early, with nothing to run
            asked = None
            named = [w for w in some if w[2]]
            if named or again:
                w = again or min(named, key=lambda w: 0 if w[1] in ASKS else 2 if w[1] in LATE else 1)
                c.stack, asked = place(p, native, tuple(w[2:5])), w
            elif lines:
                at = lines.at(c.t0, c.t1)
                if at:
                    c.stack = place(p, native, *at)
        for s in p.samples.get(p.main, []) if lines else []:
            at = lines.at(s.t - 0.002, s.t + 0.002)
            if at:
                s.stack = place(p, p.stacks.get(s.stack, ((),))[0], *at)


class Profile:
    """V8's own profile: which function ran at a time, and the line of it that was seen most."""

    def __init__(self, got):
        self.nodes = {n["id"]: n for n in got["nodes"]}
        self.up = {c: n["id"] for n in got["nodes"] for c in n.get("children", ())}
        self.ids, self.times, t = got["samples"], [], got["startTime"]
        for d in got["timeDeltas"]:
            t += d
            self.times.append(t * 1e-6)
        self.kept = {}

    def at(self, a, b):
        """The lines (file, line, function) at the sample nearest the middle of a stretch, the innermost first, or None when none is the person's."""
        i, j = bisect_left(self.times, a), bisect_left(self.times, b)
        if i >= j:
            return None
        k = min(range(i, min(j, i + 200)), key=lambda k: abs(self.times[k] - (a + b) / 2))
        return self.line(self.ids[k])

    def line(self, node):
        if node not in self.kept:
            n, leaf, out, own = self.nodes.get(node), True, [], False
            while n:
                f = n["callFrame"]
                file = spot(f)
                if (file.startswith("/") or file.startswith("node:")) and file != OURS:
                    own = own or not file.startswith("node:") and "/node_modules/" not in file
                    ticks = n.get("positionTicks") if leaf else None        # of a function further out only its first line is known
                    out.append((file, max(ticks, key=lambda x: x["ticks"])["line"] if ticks else f["lineNumber"] + 1, f["functionName"] or "(top of the file)"))
                n, leaf = self.nodes.get(self.up.get(n["id"])), False
            self.kept[node] = out if own else None
        return self.kept[node]


def go(p, names) -> None:
    """A Go library reads the network in a goroutine of its own. Name the line that asked, when only one can be meant."""
    if not p.parked:
        return
    times = [t for t, _ in p.parked]

    def asked(rows):
        """{goroutine and its stack: line} for those that wait for an answer to an HTTP request."""
        out = {}
        for g, s in rows:
            stack = p.stacks.get(s)
            if stack and any(f.lower().endswith("roundtrip") for f in names.functions(stack)):
                line = names.line(stack)
                if line:
                    out[g, s] = line[:2]
        return out
    for calls in p.calls.values():
        for c in calls:
            i = bisect_left(times, c.t0 - 1e-7)
            if i == len(times) or abs(times[i] - c.t0) > 1e-7 or (c.stack in p.stacks and names.line(p.stacks[c.stack])):
                continue
            now = asked(p.parked[i][1])
            if len(set(now.values())) > 1 and i + 1 < len(times):       # several asked: it was for the one that doesn't wait there any more
                later = asked(p.parked[i + 1][1])
                now = {k: v for k, v in now.items() if k not in later}
            if len(set(now.values())) == 1:
                c.stack = next(iter(now))[1]
