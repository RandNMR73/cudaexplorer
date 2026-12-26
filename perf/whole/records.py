"""Reads what watch.c wrote: one file for each process image. Times are the Mac's own clock, in seconds since it started."""
from __future__ import annotations

import mmap
import os
import struct
from bisect import bisect_right
from collections import defaultdict
from pathlib import Path

TICK = 125 / 3 * 1e-9               # Apple silicon's clock runs at 24 MHz. backend.py refuses other Macs
CHUNK = 64 << 10
MAGIC = 0x4B4E554843
LOG_AT, LOG_SIZE, PAGE = 60000, 1 << 30, 16384
CALL, MANY, STACK, CODE, FD, SAMPLE, TASK, THREAD, NAME, WAKE, IMAGE, INFO, CHILD, GO = range(1, 15)
ALLOC, FREE, MAP, UNMAP, HELD, REGIONS, HEAP, GOHEAP = range(32, 40)      # memory.h
NATIVE = PYTHON = 48                 # the most calls watch.c keeps of a stack
READY, TIMEOUT, TIMER, USER, PROC, PORT, OTHER = range(7)
RUNNING = 1                         # TH_STATE_RUNNING


class Call:
    """One call that was long enough, or tells who waited for whom."""
    __slots__ = ("t0", "t1", "kind", "why", "errno", "a", "b", "bytes", "cpu", "stack", "tid", "open")

    def __repr__(self):
        return f"<{self.kind} {self.t0:.6f}+{(self.t1 - self.t0) * 1e3:.3f} ms>"


class Many:
    """Small calls from one place, summed over at most a millisecond or so."""
    __slots__ = ("t0", "t1", "kind", "n", "spent", "a", "bytes", "stack", "failed", "tid")


class Sample:
    __slots__ = ("t", "user", "system", "state", "stack", "joules")        # joules: the thread's count so far, or None


class Process:
    """One program image: a process, or what it was before or after it became another program."""

    def __init__(self, path):
        self.path, self.pid, self.parent, self.how, self.program, self.main = path, 0, 0, 1, "", 0
        self.begun = self.loaded = self.ready = self.ended = self.last = None
        self.calls, self.many, self.samples = defaultdict(list), defaultdict(list), defaultdict(list)
        self.stacks, self.codes, self.fds, self.images, self.tasks, self.children = {}, {}, {}, [], [], []
        self.copies = defaultdict(list)                 # the Many of copies from memory to memory, apart: they are the program's own work and no call into the system
        self.starts, self.stops, self.handles, self.creates, self.wakes = {}, {}, {}, {}, defaultdict(list)
        self.kinds, self.looker, self.allocs, self.frees, self.named, self.dropped, self.bytes, self.log = {}, None, 0, 0, 0, 0, 0, 0
        self.events, self.held, self.regions, self.heap, self.before = [], [], {}, [0, 0, 0, 0], 0        # for memory.py
        self.goheap, self.jsheap, self.jslook = defaultdict(list), [], {}
        self.ender, self.parked, self.ours = 0, [], []         # what goroutines waited in; stretches that were our own work

    def last_thread(self):
        """The one that ended the process: any of them can."""
        return self.ender if self.ender and self.ender in self.threads() else self.main

    def threads(self):
        return sorted((set(self.calls) | set(self.many) | set(self.samples) | set(self.starts) | {self.main}) - {self.looker, 0})

    def woke(self, address, before, after, not_by):
        """The last time another thread woke whoever waits at an address, between two times: (time, thread)."""
        rows = self.wakes.get(address, ())
        i = bisect_right(rows, (before, 1 << 62, 9))
        while i and rows[i - 1][0] >= after:
            i -= 1
            if rows[i][1] != not_by:
                return rows[i][:2]
        return None


def read(path) -> Process | None:
    p = Process(path)
    size = os.path.getsize(path)
    with open(path, "rb") as f, mmap.mmap(f.fileno(), 0, access=mmap.ACCESS_READ) as whole:
        for base in range(0, size, CHUNK):
            head = struct.unpack_from("<QQ", whole, base)
            if head[0] != MAGIC:
                break
            p.bytes += CHUNK
            _chunk(p, whole[base + 16:base + CHUNK], head[1])
    for rows in (p.calls, p.many, p.samples):
        for r in rows.values():
            r.sort(key=lambda x: getattr(x, "t0", None) or x.t)
    for r in p.wakes.values():
        r.sort()
    for tid, rows in p.calls.items():
        p.calls[tid] = whole_waits(p, rows)
    p.tasks.sort()
    p.parked.sort()
    if p.begun is None:
        return None
    times = [c[-1].t1 for c in p.calls.values()] + [m[-1].t1 for m in p.many.values()] + [s[-1].t for s in p.samples.values()] + [t[0] for t in p.tasks]
    p.last = max(times, default=p.loaded)
    return p


def whole_waits(p, calls):
    """A signal, such as a profiler's own, ends a wait early and the program waits on: one wait, not many."""
    out = []
    for c in calls:
        last = out[-1] if out else None
        if last and last.errno == 4 and last.kind == c.kind and p.kinds.get(c.kind) in ("kevent", "poll", "select") and c.t0 - last.t1 < 0.0005:
            c.t0 = last.t0
            out.pop()
        out.append(c)
    return out


def _chunk(p, data, tid):
    w = memoryview(data).cast("Q")
    i, n = 0, len(w)
    while i < n:
        head = w[i]
        kind, words, extra = head & 0xFFFF, head >> 16 & 0xFFFF, head >> 32
        if not kind or not words:
            break
        j = i + 1
        if kind == CALL:
            c = Call()
            c.t0, c.t1, k, c.a, c.b, c.bytes, c.cpu, c.stack = w[j] * TICK, w[j + 1] * TICK, w[j + 2], w[j + 3], w[j + 4], w[j + 5], w[j + 6] * 1e-9, w[j + 7]
            c.kind, c.why, c.errno, c.tid, c.open = k & 0xFFFF, k >> 16 & 0xFFFF, k >> 32, tid, False
            p.calls[tid].append(c)
        elif kind == MANY:
            m = Many()
            m.t0, m.t1, k, m.spent, m.a, m.bytes, m.stack, m.failed = w[j] * TICK, w[j + 1] * TICK, w[j + 2], w[j + 3] * TICK, w[j + 4], w[j + 5], w[j + 6], w[j + 7]
            m.kind, m.n, m.tid = k & 0xFFFF, k >> 16, tid
            p.many[tid].append(m)
        elif kind == SAMPLE:
            s = Sample()
            s.t, s.user, s.system, s.state, s.stack = w[j] * TICK, w[j + 2] * 1e-9, w[j + 3] * 1e-9, w[j + 4] & 0xFFFFFFFF, w[j + 5]
            s.joules = w[j + 6] * 1e-9 if words > 7 and w[j + 6] else None
            p.samples[w[j + 1]].append(s)
        elif kind == STACK:
            native, python = w[j + 1] & 0xFFFFFFFF, w[j + 1] >> 32
            rest = w[j + 2:j + 2 + native + 2 * python].tolist()
            p.stacks[w[j]] = (tuple(rest[:native]), tuple(zip(rest[native::2], rest[native + 1::2])))
        elif kind == WAKE:
            p.wakes[w[j + 1]].append((w[j] * TICK, tid, w[j + 2]))
        elif kind == TASK:
            p.tasks.append((w[j] * TICK,) + tuple(w[j + 1:i + words]))
        elif kind == CODE:
            body = bytes(w[j + 6:i + words])[:extra]
            a, b, c = w[j + 2], w[j + 3], w[j + 4]
            first = w[j + 1] & 0xFFFFFFFF
            p.codes[w[j]] = (body[:a].decode("ascii", "replace"), body[a:a + b].decode("ascii", "replace"), first, body[a + b:a + b + c], w[j + 5])
        elif kind == FD:
            text = bytes(w[j + 5:i + words])[:extra].decode("utf-8", "replace").split("\0")[0]
            p.fds[w[j + 1] & 0xFFFFFFFF] = (chr(w[j + 2]), text, w[j + 3], w[j + 4], w[j + 1] >> 32)
        elif kind == THREAD:
            t, what = w[j] * TICK, w[j + 1]
            if what == 1:
                p.starts[tid] = (t, w[j + 2])
                p.handles.setdefault(w[j + 3], []).append((t, tid))
                p.creates[w[j + 2]] = tid
            elif what == 2:
                p.stops[tid] = t
                p.allocs, p.frees, p.named = p.allocs + w[j + 5], p.frees + w[j + 6], p.named + w[j + 7]
            elif what == 3:
                p.looker = tid
            elif what == 4:
                p.ended, p.dropped, p.ender = t, w[j + 2], tid
                p.allocs, p.frees, p.named = p.allocs + w[j + 5], p.frees + w[j + 6], p.named + w[j + 7]
        elif kind == NAME:
            said = bytes(w[j + 1:i + words])[:extra].decode()
            if w[j] == LOG_AT:
                p.log = int(said, 16)
            else:
                p.kinds[w[j]] = said
        elif kind == IMAGE:
            p.images.append((w[j + 1], bytes(w[j + 3:i + words])[:extra].decode("utf-8", "replace")))
        elif kind == INFO:
            p.loaded, p.begun, p.pid, p.parent, p.how, p.main = w[j] * TICK, w[j + 1] * TICK, w[j + 2], w[j + 3], w[j + 4], w[j + 5]
            p.ready = w[j + 7] * TICK
            p.program = bytes(w[j + 8:i + words])[:extra].decode("utf-8", "replace")
        elif kind == GO:
            pairs = w[j + 1:i + words].tolist()
            p.parked.append((w[j] * TICK, list(zip(pairs[::2], pairs[1::2]))))
        elif kind in (ALLOC, FREE, MAP, UNMAP):
            p.events.append((w[j], kind in (ALLOC, MAP), kind, *w[j + 1:i + words]))
        elif kind == HELD:
            p.held.append((w[j] * TICK, *w[j + 1:i + words]))
        elif kind == REGIONS:
            row = p.regions.setdefault(w[j], [w[j + 1] & (1 << 63) - 1, w[j + 1] >> 63, []])
            row[2] += [tuple(w[k:k + 4]) for k in range(j + 2, i + words, 4)]
        elif kind == GOHEAP:
            p.goheap[w[j]].append(w[j + 1:i + words].tolist())
        elif kind == HEAP:
            p.heap = [a + b for a, b in zip(p.heap, w[j:j + 4])]
            p.before += w[j + 4] if words > 5 else 0
        elif kind == CHILD:
            p.children.append((w[j] * TICK, w[j + 1] * TICK, w[j + 2], w[j + 3], bytes(w[j + 4:i + words])[:extra].decode("utf-8", "replace"), tid))
        i += words


def folder(where) -> list[Process]:
    """Every process image in a folder, in the order they began."""
    out = [read(f) for f in Path(where).glob("*.w")]
    out = [p for p in out if p]
    for p in out:                               # a forked child names no kinds of its own
        if not p.kinds:
            p.kinds = next((q.kinds for q in out if q.kinds), {})
        for tid, rows in list(p.many.items()):
            p.copies[tid] = [m for m in rows if p.kinds.get(m.kind) == "copy"]
            p.many[tid] = [m for m in rows if p.kinds.get(m.kind) != "copy"]
    return sorted(out, key=lambda p: p.loaded)
