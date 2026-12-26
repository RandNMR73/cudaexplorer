"""Copies from memory to memory that a program made: how much, from which line, and what to do about those that cost.

watch.c sees every call of memcpy and memmove for 4 KB or more, which is how C, C++, Rust, Swift, Python's own objects and most libraries copy, and times each. It can't tell whether a
copy was meant, so this only says where they are. A loop of a program's own that copies, a copy the compiler wrote out in place, and one inside a system library aren't seen.
"""
from __future__ import annotations

from collections import defaultdict
from pathlib import Path

NAME = "copying from memory to memory"
WORTH = 0.03                        # of the run: a line's copies under this aren't worth advice
C = (".c", ".cc", ".cpp", ".cxx", ".h", ".hpp", ".m", ".mm")


def amount(n) -> str:
    v, unit = next(((n / by, unit) for unit, by in (("GB", 1 << 30), ("MB", 1 << 20)) if n >= 0.9995 * by), (n / 1024, "KB"))
    return f"{v:,.0f} {unit}" if v >= 999.5 else f"{v:.3g} {unit}"


def by_line(run, at) -> list[tuple]:
    """[((file, line, function) or None, copies, seconds, bytes)], the longest first. `at(process, stack)` is the person's own line."""
    out = defaultdict(lambda: [0, 0.0, 0])
    for p in run.all:
        for rows in p.copies.values():
            for m in rows:
                got = out[at(p, m.stack)]
                got[0] += m.n
                got[1] += m.spent
                got[2] += m.bytes
    return sorted(((k, *v) for k, v in out.items()), key=lambda x: -x[2])


def overhead(rows, row) -> dict:
    n, t, size = (sum(x[i] for x in rows) for i in (1, 2, 3))
    top = next((x for x in rows if x[0]), None)
    more = ", ".join(f"{Path(k[0]).name}:{k[1]} {amount(b)}" for k, _, _, b in [x for x in rows if x[0]][:3])
    return row(NAME, "seen", (f"{amount(size)} in copies of 4 KB or more by memcpy and memmove, over all threads" + (f": {more}" if more else "") + ". " if n else "no copy of 4 KB or more by memcpy or memmove. ")
               + "The time is part of the program's own work. A loop of its own that copies isn't seen", n, t, None, top and top[0][:2], "measured")


def advise(rows, item_line, wall) -> list:
    """What to try for the lines whose copies cost enough. The cause is the one that most of the line's time is under."""
    out = []
    for k, n, t, size in rows[:2]:
        if not k or t < WORTH * wall:
            continue
        under = defaultdict(float)
        for (cause, _), lines in item_line.items():
            under[cause] += lines.get(k[:2], 0.0)
        cause = max((c for c in under if c), key=under.get, default=None)
        if not cause or not under[cause]:
            continue
        end = Path(k[0]).suffix
        how = ("A memoryview or a NumPy view reads the same memory without one, `out=` writes into an array that is there, and a list joined once beats adding to bytes or a string" if end == ".py" else
               "Pass a reference, move instead of copy, reserve the space before a container grows, or work in place" if end in C else "Pass a reference or a slice, or use one buffer again")
        out.append({"cause": cause, "try": f"See whether {Path(k[0]).name}:{k[1]} needs its copies: {n:,} of {amount(size / n)} each, {amount(size)} in all. {how}", "predicted": None, "at_most": round(min(1.0, t / wall), 3),
                    "why": "That is all the time the copies took, timed one by one: arithmetic, not a prediction."})
    return out
