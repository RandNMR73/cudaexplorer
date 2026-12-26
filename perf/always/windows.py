"""Reads what light.c wrote: one file for each process and window of time, as counts and a tally of call paths. Standard library only, Python 3.9."""
from __future__ import annotations

import os
import struct
from collections import defaultdict
from pathlib import Path

from whole import memory
from whole.names import LIBRARY_CODE, Names

MAGIC, PAGE = 0x32544847494C, 16384
COUNTS = ("user", "system", "instructions", "cycles", "p_instructions", "p_cycles", "p_time", "ready", "wakeups", "energy")
TIMES = ("user", "system", "p_time", "ready")
IMAGE, CODE, STACK = 1, 2, 3
FRESH = 100_000                     # ns, as in light.c
BEFORE, UNSEEN = "(loading the program, before the recording began)", "(work the looks didn't see)"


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
        self.before = [v * num // max(1, den) for v in struct.unpack_from("<2Q", raw, at + 72 + 1024)]
        a, b, self.planned = struct.unpack_from("<3Q", raw, at + 72 + 1040)
        self.switches, self.fresh = max(0, b - a), []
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
                _, user, system, n, size, fresh = struct.unpack_from("<6Q", raw, i)
                native, python = size & 0xFFFFFFFF, size >> 32
                w = struct.unpack_from(f"<{native + 2 * python}Q", raw, i + 48)
                self.fresh.append(fresh)
                self.stacks.append((user, system, n, (w[:native], tuple(zip(w[native::2], w[native + 1::2])))))
            i += words * 8
        self.unseen = self.scale()

    def scale(self) -> int:
        """Makes the sums of the looks add up to what the kernel counted, and returns the ns that no look stands for. A look is a sample: with n of them the sum is off by about 1 part in √n.
        When much more is missing than that, it is work the looks couldn't see, such as threads that lived for a moment, and it isn't shared out over what was seen."""
        d = self.spent()
        true = max(0, d["user"] + d["system"] - sum(self.before))
        real = max(1.0, (self.end - self.start) / self.planned) if self.planned else 1.0
        got, n = real * sum(u + s for u, s, _, _ in self.stacks), sum(k for _, _, k, _ in self.stacks)
        if not got or true > got * (1 + 3 / n ** 0.5):
            self.stacks = [(round(u * real), round(s * real), k, stack) for u, s, k, stack in self.stacks]
            return true - round(got)
        # macOS wakes a sleeping program together with us, to save power, so it is met at the edge of its sleep and at the start of its work too often. Two counts of the kernel limit that:
        # calls into it can't have more than its own time, and work just begun can't have more than FRESH for each time a thread was woken.
        # A program that calls the kernel all the time always looks as if it had just begun, since each call brings its times up to date. Then the rest can't have all that is left either: those
        # looks stand for the time between looks and chance, and what is more than that goes back.
        parts = []
        for (u, s, _, stack), new in zip(self.stacks, self.fresh):
            call = self.path_of(stack).endswith("/libsystem_kernel.dylib")
            parts.append((u + s, 0, 0) if call else (0, min(new, u + s), u + s - min(new, u + s)))
        have, left, scale = [sum(p[i] for p in parts) for i in range(3)], true, [0.0, 0.0, 0.0]
        settled = sum(k * p[2] / (u + s) for (u, s, k, _), p in zip(self.stacks, parts) if u + s)
        for i, most in ((0, max(0, d["system"] - self.before[1])), (1, self.woken() * FRESH), (2, true)):
            rest = sum(have[i:])
            if i == 1:
                most = max(most, left - real * have[2] * (1 + 3 / settled ** 0.5 if settled else 1))
            scale[i] = left / rest if rest else 0.0
            if i < 2 and have[i] * scale[i] > most and rest > have[i]:
                scale[i] = most / have[i]
            left -= have[i] * scale[i]
        out = []
        for (u, s, k, stack), p in zip(self.stacks, parts):
            f = sum(a * b for a, b in zip(p, scale)) / (u + s) if u + s else 0.0
            out.append((round(u * f), round(s * f), k, stack))
        self.stacks = out
        return 0

    def woken(self) -> int:
        """How often a thread of the program was woken. The kernel counts wake-ups by a timer or a device, and each look is one of them. Those by another thread aren't counted: what is left of the
        switches stands for them. In tests a look came with up to 3 switches and a timed sleep with up to 5 (Apple M3, macOS 15.8)."""
        timed = max(0, self.last["wakeups"] - self.first["wakeups"] - self.looks)
        return timed + max(0, self.switches - 3 * self.looks - 5 * timed)

    def path_of(self, stack) -> str:
        """The file with the code the thread was in."""
        at = max((i for i in self.images if stack[0] and i[0] <= stack[0][0]), default=(0, ""))
        return at[1]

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
        return [(w, [(u, s, k, memory.frames_of(n, stack, plumbing=False)) for u, s, k, stack in w.stacks] + [(ns, 0, 0, [(name, "", 0, "part")]) for ns, name in ((sum(w.before), BEFORE), (w.unseen, UNSEEN)) if ns])
                for w, (n, _) in zip(windows, names)]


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
