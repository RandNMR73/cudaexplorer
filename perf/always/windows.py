"""Reads what light.c wrote: one file for each process and window of time, as counts and a tally of call paths. Standard library only, Python 3.9."""
from __future__ import annotations

import os
import struct
from collections import defaultdict
from pathlib import Path

from whole import memory
from whole.names import LIBRARY_CODE, Names

MAGIC, PAGE = 0x31544847494C, 16384
COUNTS = ("user", "system", "instructions", "cycles", "p_instructions", "p_cycles", "p_time", "ready", "wakeups", "energy")
TIMES = ("user", "system", "p_time", "ready")
IMAGE, CODE, STACK = 1, 2, 3


class Bad(Exception):
    pass


class Window:
    """`first` and `last` are the kernel's counts for the process since it began, at the two ends of the window; times in ns. `ours_*` is the recorder's own part of them."""

    def __init__(self, path):
        self.path = Path(path)
        raw = self.path.read_bytes()
        if len(raw) < PAGE or struct.unpack_from("<Q", raw)[0] != MAGIC:
            raise Bad(f"{self.path.name} isn't a finished window")
        h = struct.unpack_from("<10Q", raw)
        _, self.pid, self.parent, self.how, self.number, num, den, self.began, self.start, self.end = h
        at = 80
        sets = []
        for i in range(4):
            v = dict(zip(COUNTS, struct.unpack_from("<10Q", raw, at)))
            for k in TIMES:
                if not (i >= 2 and k == "user"):            # the recorder's own time is in ns already
                    v[k] = v[k] * num // max(1, den)
            if i < 2:
                v["ready"] = max(0, v["ready"] - v["user"] - v["system"])     # the kernel's count has the running in it
            sets.append(v)
            at += 80
        self.first, self.last, self.ours_first, self.ours_last = sets
        self.looks, self.samples, self.lost, self.stopped, self.interval, self.work, self.ended, self.threads, used = struct.unpack_from("<9Q", raw, at)
        self.program = raw[at + 72:at + 72 + 1024].split(b"\0")[0].decode("utf-8", "replace")
        self.images, self.codes, self.stacks = [], {}, []
        i, end = PAGE, min(len(raw), PAGE + used)
        while i + 8 <= end:
            kind, words = struct.unpack_from("<II", raw, i)
            i += 8
            if i + words * 8 > end:
                break
            if kind == IMAGE:
                b, n = struct.unpack_from("<QQ", raw, i)
                self.images.append((b, raw[i + 16:i + 16 + n].decode("utf-8", "replace")))
            elif kind == CODE:
                ident, first, a, b, c, version = struct.unpack_from("<QqQQQQ", raw, i)
                t = i + 48
                self.codes[ident] = (raw[t:t + a].decode("utf-8", "replace"), raw[t + a:t + a + b].decode("utf-8", "replace"), first, raw[t + a + b:t + a + b + c], version)
            elif kind == STACK:
                _, user, system, n, size = struct.unpack_from("<5Q", raw, i)
                native, python = size & 0xFFFFFFFF, size >> 32
                w = struct.unpack_from(f"<{native + 2 * python}Q", raw, i + 40)
                self.stacks.append((user, system, n, (w[:native], tuple(zip(w[native::2], w[native + 1::2])))))
            i += words * 8

    def spent(self) -> dict:
        """What the process used in this window, without the recorder's own part."""
        out = {k: self.last[k] - self.first[k] for k in COUNTS}
        for k in ("user", "instructions", "cycles", "p_instructions", "p_cycles"):
            out[k] = max(0, out[k] - (self.ours_last[k] - self.ours_first[k]))
        return out

    def ours(self) -> dict:
        return {k: self.ours_last[k] - self.ours_first[k] for k in ("user", "instructions", "cycles")}


class Symbols:
    """Function names and lines. What was looked up once isn't asked again: a recording has a new window every minute, with mostly the same addresses."""

    def __init__(self):
        self.known = {}                     # (path, when it was built, offset): frames

    @staticmethod
    def built(path, before) -> float | None:
        """None when the file is gone or was built after the window: its names would be wrong."""
        try:
            t = os.path.getmtime(path)
        except OSError:
            return None
        return t if t <= before else None

    def paths(self, windows) -> list:
        """[(window, [(user, system, samples, frames)])], frames being (name, file, line, kind), the outermost first."""
        names = []
        for w in windows:
            n = Names(w)
            for _, _, _, stack in w.stacks:
                n.add(stack)
            for (base, path), pcs in list(n.want.items()):
                t = self.built(path, w.end / 1e9)
                left = []
                for pc in pcs:
                    got = self.known.get((path, t, pc - base))
                    if got:
                        n.known[pc] = got
                    elif t is not None:
                        left.append(pc)
                n.want[base, path] = left
                if not left:
                    del n.want[base, path]
            names.append((n, {k: list(v) for k, v in n.want.items()}))
        if any(n.want for n, _ in names):
            Names.resolve([n for n, _ in names])
        for w, (n, asked) in zip(windows, names):
            for (base, path), pcs in asked.items():
                t = self.built(path, w.end / 1e9)
                for pc in pcs:
                    self.known[path, t, pc - base] = n.known[pc]
        return [(w, [(u, s, k, memory.frames_of(n, stack, plumbing=False)) for u, s, k, stack in w.stacks]) for w, (n, _) in zip(windows, names)]


def place(frames) -> tuple:
    """The frame a sample counts for: the innermost line of the person's own code, else the innermost function. (name, file, line, kind)"""
    own = next((f for f in reversed(frames) if f[3] == "own" and f[1] and not LIBRARY_CODE.search(f[1])), None)
    return own or next((f for f in reversed(frames) if f[3] == "own"), None) or (frames[-1][0], frames[-1][1], 0, frames[-1][3])


def by_place(rows) -> dict:
    """{frame: ns} over [(user, system, samples, frames)]."""
    out = defaultdict(int)
    for user, system, _, frames in rows:
        out[place(frames)] += user + system
    return dict(out)


def finished(folder) -> list:
    """The windows nobody writes any more: .win files, and .live ones whose process is gone (it was killed, and its file is good to the last look)."""
    out = sorted(Path(folder).glob("*.win"))
    for f in Path(folder).glob("*.live"):
        try:
            os.kill(int(f.name.split("-")[0]), 0)
        except ProcessLookupError:
            out.append(f)
        except (ValueError, PermissionError):
            pass
    return out
