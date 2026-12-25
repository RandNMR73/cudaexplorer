"""One recording -> one small summary for each device in it (docs/PERF_JOB.md). It can run where the recording is, and in parallel.

    python3 job/job_part.py RECORDING...  --out FOLDER

A summary keeps what crosses devices: every exchange with its start and end. Of the rest it keeps sums. Its size is bounded: above MOST_KEPT exchanges only every second,
fourth, eighth... step is kept in detail, counted by step number, so that every device keeps the same ones without asking the others. Sums use everything.
"""
from __future__ import annotations

import argparse
import base64
import bisect
import hashlib
import heapq
import json
import os
import sys
import zlib
from array import array
from pathlib import Path

HERE = Path(__file__).resolve().parent
for at in (HERE, HERE.parent / "perf"):
    if str(at) not in sys.path:
        sys.path.append(str(at))
import parts  # noqa: E402
import job_read as read  # noqa: E402

FORMAT = "job part 1"
READER = hashlib.sha256(b"".join(Path(f).read_bytes() for f in (__file__, read.__file__))).hexdigest()[:12]         # which code made a summary: one kept beside a recording is made again when the code changes
MOST_KEPT = 8192                # exchanges kept one by one in a summary
MOST_STEPS = 16384              # rows of steps
FEWEST = 4                      # steps kept in detail before exchanges inside a step are thinned out instead
KINDS = ("compute", "comm", "copy", "input", "host", "idle")            # what a device's time is split into. A moment counts for the first that holds
ROW = ("loop", "step", "start", "end", *KINDS, "hidden", "items", "cpu_ns")             # hidden: exchanging data behind computing. -1 is not known
COMM = ("group", "op", "loop", "step", "nth", "start", "time", "exposed", "bytes", "peer", "compute", "input", "host", "copy")        # the last four: since the exchange before
NAMES = 64                      # kinds of work kept by name


class Cover:
    """The moments at which something was going on: overlapping pieces count once. Memory is that of the pieces that don't touch."""

    def __init__(self):
        self.a, self.b, self.new, self.sums = array("q"), array("q"), [], None

    def add(self, a, b):
        if b <= a:
            return
        if not self.a or a >= self.a[-1]:                   # most recordings are in order of time, so most pieces go straight into the arrays
            self.sums = None
            if self.a and a <= self.b[-1]:
                self.b[-1] = max(self.b[-1], b)
            else:
                self.a.append(a)
                self.b.append(b)
        else:
            self.new.append((a, b))
            if len(self.new) >= max(1 << 17, len(self.a) // 2):
                self.pack()

    def pack(self):
        if self.new:
            self.new.sort()
            a, b = array("q"), array("q")
            for x, y in heapq.merge(zip(self.a, self.b), self.new):
                if b and x <= b[-1]:
                    if y > b[-1]:
                        b[-1] = y
                else:
                    a.append(x)
                    b.append(y)
            self.a, self.b, self.sums, self.new = a, b, None, []
        return self

    def total(self, a, b) -> int:
        """How much of the time from a to b is covered."""
        self.pack()
        if self.sums is None:
            self.sums, n = array("q", [0]), 0
            for x, y in zip(self.a, self.b):
                n += y - x
                self.sums.append(n)
        i, j = bisect.bisect_right(self.b, a), bisect.bisect_left(self.a, b)
        if i >= j:
            return 0
        return self.sums[j] - self.sums[i] - max(0, a - self.a[i]) - max(0, self.b[j - 1] - b)

    def without(self, other) -> "Cover":
        """What is covered here and not there."""
        self.pack()
        other.pack()
        out, j, n = Cover(), 0, len(other.a)
        for a, b in zip(self.a, self.b):
            while j < n and other.b[j] <= a:
                j += 1
            k = j
            while k < n and other.a[k] < b:
                if other.a[k] > a:
                    out.a.append(a)
                    out.b.append(other.a[k])
                a = max(a, other.b[k])
                k += 1
            if a < b:
                out.a.append(a)
                out.b.append(b)
        return out


def both(x, y) -> Cover:
    out = Cover()
    x.pack(), y.pack()
    for a, b in heapq.merge(zip(x.a, x.b), zip(y.a, y.b)):
        out.add(a, b)
    return out


def runs(ranks) -> list:
    """Ranks as [first, how many, step]: a group of 10,000 is three numbers."""
    out, r, i = [], sorted(set(ranks)), 0
    while i < len(r):
        if i + 1 == len(r):
            out.append([r[i], 1, 1])
            break
        d, j = r[i + 1] - r[i], i + 1
        while j + 1 < len(r) and r[j + 1] - r[j] == d:
            j += 1
        if j == i + 1 and j + 1 < len(r):                   # two alone aren't a run: the second may begin a longer one
            out.append([r[i], 1, 1])
            i += 1
            continue
        out.append([r[i], j - i + 1, d])
        i = j + 1
    return out


def ranks_in(group) -> list:
    return [a + i * d for a, n, d in group for i in range(n)]


def pack(numbers) -> str:
    """Whole numbers as text, small and quick in both directions."""
    a = array("q", numbers)
    if sys.byteorder == "big":
        a.byteswap()
    return base64.b64encode(zlib.compress(a.tobytes(), 1)).decode()


def unpack(said) -> array:
    a = array("q")
    a.frombytes(zlib.decompress(base64.b64decode(said)))
    if sys.byteorder == "big":
        a.byteswap()
    return a


def rows_of(packed, wide) -> list:
    a = unpack(packed["data"])
    return [a[i:i + wide] for i in range(0, len(a), wide)]


class Builder:
    """One device's events, added up. `base` holds what the file says of no device in particular, such as the host's work."""

    def __init__(self, base=None):
        self.meta, self.base = {}, base
        self.cover = {k: Cover() for k in ("compute", "comm", "copy", "input", "host")}
        self.steps, self.comms, self.groups, self.amounts, self.work = [], [], {}, [], {}
        self.notes, self.numa, self.peak, self.memory, self.copied, self.count = [], None, 0, None, None, 0
        self.first, self.last = None, None

    def add(self, e):
        k = e[0]
        if k == "meta":
            self.meta.update({x: y for x, y in e[1].items() if y is not None})
        elif k == "note":
            if e[1] not in self.notes:
                self.notes.append(e[1])
        elif k == "group":
            self.groups[e[1]] = (e[2], e[3])
        elif k == "memory":
            self.peak, self.memory = max(self.peak, e[1]), e[2] or self.memory
        elif k == "numa":
            self.numa = e[1]
        elif k == "amount":
            self.amounts.append(e[1:])
        elif k == "step":
            self.steps.append((e[3], e[4], e[1], e[2], e[5]))
            self.edge(e[3], e[4])
        elif e[2] >= e[1]:
            a, b = e[1], e[2]
            self.count += 1
            if k != "host":
                self.edge(a, b)
            self.cover[k].add(a, b)
            if k == "comm":
                self.comms.append(e[1:])
            elif k == "compute":
                self.work[e[3]] = parts.add(self.work.get(e[3]), b - a)
            elif k == "copy":
                self.copied = parts.add(self.copied, max(0, int(e[4] or 0)))

    def edge(self, a, b):
        self.first = a if self.first is None or a < self.first else self.first
        self.last = b if self.last is None or b > self.last else self.last

    def join(self):
        """Take in what was said of the whole file."""
        x = self.base
        if x:
            self.meta = {**x.meta, **self.meta}
            self.cover = {**self.cover, "host": x.cover["host"], "input": both(self.cover["input"], x.cover["input"])}
            self.steps, self.amounts, self.groups = self.steps or x.steps, [*self.amounts, *x.amounts], {**x.groups, **self.groups}
            self.notes, self.numa, self.peak, self.memory = [*x.notes, *self.notes], self.numa or x.numa, self.peak or x.peak, self.memory or x.memory

    def summary(self) -> dict:
        self.join()
        m, notes, kind = self.meta, list(self.notes), self.meta.get("kind") or "gpu"
        steps, seen = [], set()
        for s in sorted(self.steps, key=lambda s: s[:2]):
            if (s[2], s[3]) in seen:                       # a step that occurs twice in one part can't be matched
                notes.append(f"Step {s[3]} occurs more than once here. Only the first is used.")
            else:
                seen.add((s[2], s[3]))
                steps.append(s)
        if not steps:
            steps = [(self.first, self.last, None, 0, "counted")]
            notes.append("Nothing marks the steps of the program, so the whole recording is taken as one. Exchanges are matched by their order alone, which goes wrong if one part began recording later.")
        loops = sorted({s[2] or "" for s in steps})
        cover, comm, busy = self.cover, self.cover["comm"], self.cover["compute"]
        begins, amounts = [s[0] for s in steps], {}
        for at, what, n in self.amounts:
            i = bisect.bisect_right(begins, at) - 1
            if i >= 0:
                amounts[i, what] = amounts.get((i, what), 0) + int(n)
        rest, bare = busy, {"compute": busy}                # each kind without what comes before it in KINDS, so that they add up to the time
        for k in KINDS[1:-1]:
            bare[k] = cover[k].without(rest)
            rest = both(rest, bare[k])
        marked = bool(busy.pack().a)

        def split(a, b, cpu=-1):
            got = [bare[k].total(a, b) for k in KINDS[:-1]]
            left = b - a - sum(got)
            if kind == "cpu" and not marked:                # a program that marks only its waits was computing in between, as far as it had a core
                off = max(0, left - cpu) if cpu >= 0 else 0
                return [left - off, *got[1:], off]
            return [*got, left]
        rows = []
        for i, (a, b, loop, n, _) in enumerate(steps):
            cpu = amounts.get((i, "cpu_ns"), -1)
            got = split(a, b, cpu)
            rows.append([loops.index(loop or ""), n, a, b, *got, comm.total(a, b) - got[1], amounts.get((i, "items"), -1), cpu])
        a, b = steps[0][0], max(s[1] for s in steps)
        got = split(a, b, sum(r[-1] for r in rows) if all(r[-1] >= 0 for r in rows) else -1)
        whole = {"start": a, "end": b, **dict(zip(KINDS, got)), "hidden": comm.total(a, b) - got[1]}
        thin = 1
        while len(rows) > MOST_STEPS:
            thin *= 2
            rows = [r for r in rows if r[1] % thin == 0]

        keys, ops = sorted(self.groups, key=str), sorted({c[2] for c in self.comms})
        nth, kept, tally, before, homeless = {}, [], {}, 0, 0
        at = lambda c: c[0] if c[7] is None else c[7]           # noqa: E731  when the host asked for it, where that is known: that order is the same on every rank
        self.comms.sort(key=lambda c: (at(c), c[0]))
        seqs = {}
        for c in self.comms:
            seqs.setdefault(c[3], []).append(c[6])
        by_seq = {g for g, x in seqs.items() if None not in x and len(set(x)) == len(x)}
        number = {k: i for i, k in enumerate(keys)}
        for c in self.comms:
            t, size = c[1] - c[0], max(0, int(c[4] or 0))
            exposed = t - busy.total(c[0], c[1])
            x = tally.setdefault((c[2], size, c[3]), {"op": c[2], "bytes": size, "group": number.get(c[3], -1), "time": None, "exposed": None})
            x["time"], x["exposed"] = parts.add(x["time"], t), parts.add(x["exposed"], exposed)
            i = bisect.bisect_right(begins, at(c)) - 1
            if i < 0 or c[3] not in number:
                before += i < 0
                homeless += i >= 0
                continue
            loop, n, peer = loops.index(steps[i][2] or ""), steps[i][3], -1 if c[5] is None else int(c[5])
            slot = (c[3], c[2] if c[2] in ("send", "recv") else "", loop, n, peer if c[2] in ("send", "recv") else -1)
            count = nth[slot] = nth.get(slot, -1) + 1
            kept.append([number[c[3]], ops.index(c[2]), loop, n, int(c[6]) if c[3] in by_seq else count, c[0], t, exposed, size, peer])
        if before:
            notes.append(f"{before:,} exchanges came before the first step and are in the sums only.")
        if homeless:
            notes.append(f"{homeless:,} exchanges name no group, so they can't be matched with another rank's.")
        level = [1, 1]
        while len(kept) > MOST_KEPT:
            if len({(r[2], r[3]) for r in kept if r[3] % (level[0] * 2) == 0}) >= FEWEST:
                level[0] *= 2
            else:
                level[1] *= 2
            kept = [r for r in kept if r[3] % level[0] == 0 and r[4] % level[1] == 0]
        kept.sort(key=lambda r: (r[5], r[4]))
        begin, was, last = {(loops.index(s[2] or ""), s[3]): s[0] for s in steps}, None, 0
        for r in kept:                                      # what this device did between two exchanges
            if (r[2], r[3]) != was:
                was = (r[2], r[3])
                last = begin[was]
            got = split(last, max(last, r[5]))
            r += [got[0], got[3], got[4], got[2]]
            last = max(last, r[5] + r[6])
        rank, said = m.get("rank"), None
        if rank is None and m.get("rank_in_name") is not None:
            rank, said = m["rank_in_name"], "the file's name"
        part = {**{k: m.get(k) for k in parts.FIELDS}, "rank": rank, "clock": m.get("clock") or {"kind": "none", "zero": None}}
        return {"format": FORMAT, "reader": READER, "part": part, "rank_from": said, "kind": kind, "tool": m.get("tool", ""), "machine": m.get("machine"), "made_up": bool(m.get("made_up")), "source": m.get("source", "recorded"),
                "whole": whole, "loops": loops, "from": sorted({s[4] for s in steps}), "steps": {"n": len(rows), "every": thin, "of": len(steps), "data": pack(x for r in rows for x in r)},
                "groups": [{"name": self.groups[k][1], "ranks": None if self.groups[k][0] is None else runs(self.groups[k][0]), "by": "number" if k in by_seq else "order"} for k in keys],
                "ops": ops, "comms": {"n": len(kept), "level": level, "of": len(self.comms), "data": pack(x for r in kept for x in r)}, "tally": [tally[k] for k in sorted(tally, key=str)],
                "work": dict(sorted(self.work.items(), key=lambda x: (-x[1]["total"], x[0]))[:NAMES]), "copied": self.copied, "memory": {"peak": self.peak, "total": self.memory} if self.peak else None,
                "numa": self.numa, "events": self.count, "notes": notes}


def summarise(path) -> list:
    """The summaries of every device in one recording."""
    shared, by = Builder(), {}
    for dev, e in read.events(path):
        if dev is None:
            shared.add(e)
        else:
            if dev not in by:
                by[dev] = Builder(shared)
            by[dev].add(e)
    named = {d: b for d, b in by.items() if b.count}
    if not named:
        if not shared.count and not shared.steps:
            raise read.NotAJob(f"{Path(path).name} holds no work, no exchange and no step.")
        for b in by.values():
            shared.meta = {**b.meta, **shared.meta}
        out = [shared]
    else:
        out = [named[d] for d in sorted(named, key=str)]
        for b in out if len(out) > 1 else ():               # the file has one rank and several devices, so that rank names none of them
            b.meta.setdefault("rank", None)
    return [{**b.summary(), "file": Path(path).name} for b in out]


def write(summary, folder, name) -> Path:
    file = Path(folder) / f"{name}.jobpart"
    tmp = file.with_name(f".{file.name}.{os.getpid()}")
    tmp.write_text(json.dumps(summary, separators=(",", ":")), encoding="utf-8")
    os.replace(tmp, file)
    return file


def one(args):
    """For a pool of processes: summarise one file, or say why not."""
    path, folder = args
    try:
        got = summarise(path)
    except (read.NotAJob, OSError, EOFError, ValueError, KeyError, TypeError, IndexError) as err:
        return str(path), [], str(err) if isinstance(err, read.NotAJob) else f"{Path(path).name} is damaged: {type(err).__name__}: {err}"
    stem = Path(path).name
    return str(path), [str(write(s, folder, stem if len(got) == 1 else f"{stem}.{i}")) for i, s in enumerate(got)], None


def main(argv=None):
    ap = argparse.ArgumentParser(description="Summarise recordings where they are. Copy the summaries (.jobpart) to one folder and give that to: python3 explorer.py job FOLDER")
    ap.add_argument("files", nargs="+")
    ap.add_argument("--out", default=".", help="the folder for the summaries (this one)")
    a = ap.parse_args(argv)
    Path(a.out).mkdir(parents=True, exist_ok=True)
    bad = 0
    for f in a.files:
        _, made, why = one((f, a.out))
        bad += bool(why)
        print(why or "\n".join(f"{x} ({os.path.getsize(x):,} bytes)" for x in made))
    return 1 if bad else 0


if __name__ == "__main__":
    raise SystemExit(main())
