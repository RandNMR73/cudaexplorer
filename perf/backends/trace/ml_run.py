"""One recorded run of a GPU program, whichever tool saved it: what the host's threads and the GPU's streams did when, and which call started which work.

ml_torch.py and ml_nsys.py fill a `Run`; ml_account.py works out where the time went, and ml_explain.py writes the record. Times are whole nanoseconds.
"""
from __future__ import annotations

import bisect
import re
from dataclasses import dataclass, field
from functools import lru_cache

LABEL, PYTHON, OP, CALL, SYSTEM = "label", "python", "op", "call", "system"         # a host event: the program's own label, a Python function, a framework's operator, a CUDA or HIP call, an operating system call
ORDER = {LABEL: 0, PYTHON: 1, OP: 2, SYSTEM: 3, CALL: 4}
KERNEL, TALK, COPY, FILL = "kernel", "talk", "copy", "fill"                         # GPU work. `talk` is a collective's own kernel
STEP = re.compile(r"^(.*?)[ #:_]*#?(\d+)$")


@dataclass
class Event:
    """Something on a host thread."""
    start: int
    end: int
    kind: str
    name: str
    args: dict = field(default_factory=dict)
    up: "Event | None" = None           # what it is inside
    thread: object = None

    def ups(self):
        """Itself and everything it is inside, the innermost first."""
        e = self
        while e is not None:
            yield e
            e = e.up


@dataclass
class Work:
    """Something on a GPU."""
    start: int
    end: int
    kind: str
    name: str
    gpu: object = 0
    stream: object = 0
    link: object = None                 # the number a call shares with the work it started
    args: dict = field(default_factory=dict)
    call: Event | None = None           # the call that started it


def is_step(e) -> bool:
    """Whether a label marks one turn of the program's loop."""
    return e.name.startswith("ProfilerStep#") or "step" in e.args


class Thread:
    """One host thread's events, each inside the one that was running when it began."""

    def __init__(self, key, name, events):
        self.key, self.name = key, name
        self.events = sorted(events, key=lambda e: (e.start, -e.end, ORDER[e.kind]))
        self.cuts, self.inside = [], []         # from cuts[i] on, the innermost event was inside[i], or None

        def mark(t, e):
            if self.cuts and self.cuts[-1] == t:
                self.inside[-1] = e
            else:
                self.cuts.append(t)
                self.inside.append(e)
        stack = []
        for e in self.events:
            e.thread = self
            while stack and stack[-1].end <= e.start:
                done = stack.pop()
                mark(done.end, stack[-1] if stack else None)
            if stack:
                e.up = stack[-1]
                e.end = min(e.end, stack[-1].end)       # rounded times can stick out by a little
            stack.append(e)
            mark(e.start, e)
        while stack:
            done = stack.pop()
            mark(done.end, stack[-1] if stack else None)

    def during(self, lo, hi):
        """[(start, end, the innermost event or None)] from lo to hi, without a hole."""
        i, now = bisect.bisect_right(self.cuts, lo) - 1, lo
        while now < hi:
            end = min(hi, self.cuts[i + 1]) if i + 1 < len(self.cuts) else hi
            if end > now:
                yield now, end, self.inside[i] if i >= 0 else None
            now, i = max(now, end), i + 1

    def before(self, t):
        """(start, the innermost event or None) of the stretch that ends at t; the start is None at the thread's beginning."""
        i = bisect.bisect_left(self.cuts, t) - 1
        return (self.cuts[i], self.inside[i]) if i >= 0 else (None, None)


@dataclass
class Run:
    tool: str
    threads: dict = field(default_factory=dict)         # key -> Thread
    work: list = field(default_factory=list)
    steps: list = field(default_factory=list)           # (name, number, start, end)
    waits: list = field(default_factory=list)           # (gpu, stream, number of the waiting call, the stream it waits for, number of the call that marked the spot there)
    recorder: list = field(default_factory=list)        # (start, end, name): when the tool that recorded held the program up
    series: list = field(default_factory=list)          # {name, unit, said, points: [(time, value)]}
    talks: list = field(default_factory=list)           # collectives, see ml_torch.read
    machines: dict = field(default_factory=dict)        # gpu -> its name
    detail: str = ""
    part: dict | None = None                            # which part of a job, as FORMAT.md has it
    zero: int = 0                                       # the file's time at this run's time 0
    whole: tuple | None = None                          # all the file covers
    begin: int = 0
    end: int = 0
    cut: str = ""                                       # why less than the whole file is explained
    grain: int = 1                                      # its times move in steps of this many ns
    has: dict = field(default_factory=dict)             # what was switched on: python, shapes, waits
    notes: list = field(default_factory=list)
    untried: str = ""                           # said right under the answer when the reader never saw a real file

    def close(self):
        """Link the work to its calls and choose the part to explain: the steps when there are any, without the recorder's start and stop."""
        calls = {}
        for t in self.threads.values():
            for e in t.events:
                if e.kind == CALL and e.args.get("link") is not None:
                    calls.setdefault(e.args["link"], e)
        for w in self.work:
            w.call = calls.get(w.link) if w.link is not None else None
            if w.call is not None and w.call.start > w.end:         # two clocks that don't agree, or a number used twice
                w.call = None
        self.work.sort(key=lambda w: (w.start, w.end))
        ends = [w.end for w in self.work]
        starts = [w.call.start if w.call else w.start for w in self.work]
        inside = self.steps and [w.end - w.start for w in self.work if any(a <= (w.call or w).start < b for _, _, a, b in self.steps)]
        if self.steps and self.work and sum(inside) < 0.5 * sum(w.end - w.start for w in self.work):
            self.notes.append(f"The file marks {len(self.steps)} step{'s' if len(self.steps) > 1 else ''}, but most of the GPU's work was started outside of them, so they aren't used.")
            self.steps = []
        if self.steps and self.work:                # the recorder can stop just after a step began, which leaves a stub without work
            full = [x for x in self.steps if any(x[2] <= (w.call or w).start < x[3] for w in self.work)]
            if len(full) < len(self.steps):
                self.notes.append(f"{len(self.steps) - len(full)} of the {len(self.steps)} steps in the file started no work on the GPU and are left out.")
                self.steps = full
        if self.steps:
            self.steps.sort(key=lambda s: (s[2], s[3]))
            self.begin, last = self.steps[0][2], max(s[3] for s in self.steps)
            late = [w.end for w in self.work if w.call and self.begin <= w.call.start < last]
            self.end = max([last, *late])
            self.cut = "steps"
        elif self.work:
            self.begin, self.end = min(starts), max(ends)
            self.cut = "work"
        elif self.whole:
            self.begin, self.end = self.whole
        return self


def number(name):
    """A label without the number at its end, and the number: `ProfilerStep#12` is ("ProfilerStep", 12)."""
    m = STEP.match(name)
    return (m[1], int(m[2])) if m and m[1] and len(m[2]) < 16 else (name, None)


@lru_cache(maxsize=1 << 16)
def short(name, most=120):
    """A kernel's name as a person says it: no return type, namespaces, template or parameters."""
    s = re.sub(r"\(anonymous namespace\)::|\{lambda[^{}]*\}(#\d+)?|->", "", re.sub(r"operator ?\(\)", "operator", name))
    out, deep = [], 0
    for c in s:
        if c in "<(":
            deep += 1
        elif c in ">)":
            deep = max(0, deep - 1)
        elif not deep:
            out.append(c)
    s = re.sub(r"\s*(const|\[clone.*|\.kd)$", "", "".join(out).strip())
    return (s.split()[-1].split("::")[-1] if s.split() else name)[:most] or name[:most]
