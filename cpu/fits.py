"""Which sizes leave each cache of a chip: what a call whose size was made up says beside it, and how to choose another."""
from __future__ import annotations

import functools
import math

import anyfn
import caches
import core

def another(n):
    """How to choose a size, with one that isn't the size just used."""
    return f"To choose the size, write //@ n = {4 * n} above the function (on the command line also --n {4 * n})."


@functools.lru_cache(maxsize=64)
def _levels(chip):
    """(the chip's name, [(level's name, bytes)]) of the caches that hold data, the nearest first. None when nobody has filled them in."""
    try:
        got = caches.chip(chip)
    except core.Refused:
        return None
    m, by = caches._module("model"), {x["id"]: x for x in got["memory"]}
    at, out = next(iter(got["starts"].values()), None), []
    while at in by and len(out) < 9:
        size = m.value(by[at], "size")
        if by[at]["kind"] == "cache" and isinstance(size, (int, float)):
            out.append((by[at].get("name", at), int(size)))
        at = by[at].get("next")
    return (got["name"], out) if out else None


def _called(name):
    """A level's name inside a sentence: the L1 data cache, the second cache."""
    return "the " + (name if name[1:2].isdigit() else name[:1].lower() + name[1:]) + ("" if "cache" in name.lower() else " cache")


def of_target(target):
    """The chip file for a build's target: this Mac's own for its own builds."""
    goal = core.TARGETS.get(target, {})
    return None if target == "arm-native" else goal.get("same_as") or goal.get("chip") or target


def grows(p, n):
    """(a, k, d): the call's data is a + k * n ** d bytes, from its size at n, at half of it and at a quarter. None when it grows in no such way."""
    if n < 4:
        return None
    n4 = [anyfn.sized(p, n // by) for by in (1, 2, 4)]
    now, half, last = (x["bytes"] for x in n4)
    if not all(x["checked"] for x in n4) or not now > half > last:
        return None
    ratio = (now - half) / (half - last)                            # doubling n doubles, or squares, or cubes what each doubling adds
    d = round(math.log2(ratio))
    if d not in (1, 2, 3) or abs(ratio - 2 ** d) > .15 * 2 ** d:
        return None                                                 # no size is better than a wrong one
    k = (now - half) / (n ** d - (n // 2) ** d)
    return now - k * n ** d, k, d


def first(line, size):
    """The smallest n whose data is more than `size` bytes."""
    a, k, d = line
    n = max(1, int(max(0, (size - a) / k) ** (1 / d)) - 1)
    while a + k * n ** d <= size:
        n += 1
    return n


def leaves(p, chip=None):
    """In words, the first size that leaves each cache of the chip. Empty when the size was given, or when nobody knows."""
    if not p["call"]["free"]:
        return ""
    try:
        line, there = grows(p, p["n"]), _levels(chip)
    except core.Refused:
        line = there = None
    said = [f"{_called(name)} from n = {n:,}" for name, n in ((name, first(line, size)) for name, size in there[1]) if n < 10 ** 9] if line and there else []
    return (f"On {there[0]} the data no longer fits {', '.join(said[:-1]) + ' and ' + said[-1] if len(said) > 1 else said[0]}." if said else "")
