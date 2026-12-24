"""Turns C = A x B into the chip's commands: which tile when, which panels to keep in the scratchpad, and which to fetch ahead.

The grid makes one tile of C at a time, GRID x GRID sums. A tile needs a panel of A (its rows, one step after another) and a panel of B (its
columns). Panels lie one behind another in main memory, padded with zeros to the grid's width; packing them isn't counted.
"""
from __future__ import annotations

import struct
from collections import defaultdict

LOAD, MUL, STORE, WAIT, END = range(5)
NAMES = ("load", "mul", "store", "wait", "end")
MOST, MOST_STEPS, MOST_COMMANDS, MEMORY = 256, 300_000, 1 << 14, 1 << 19


def up(a, b):
    return -(-a // b)


def order_of(i_n, j_n, parts, keep) -> list:
    """Every multiply, as (row tile, column tile, part of K). The scratchpad keeps `keep` panels of each matrix: those of one stay there until all of the
    other have used them, and of the two ways round the one with fewer loads is taken."""
    def order(outer, inner, flip):
        block = inner if inner <= keep else max(1, keep - 1)            # one place stays free for the panel that is fetched ahead
        return [((y, x, 0) if flip else (x, y, 0)) for at in range(0, inner, block) for x in range(outer) for y in range(at, min(inner, at + block))]
    if parts > 1:                                                       # not even one whole panel fits: one tile after another, part by part
        return [(i, j, c) for i in range(i_n) for j in range(j_n) for c in range(parts)]
    again = lambda outer, inner: outer * (1 if inner <= keep else up(inner, max(1, keep - 1))) + inner                      # noqa: E731
    return order(i_n, j_n, False) if again(i_n, j_n) <= again(j_n, i_n) else order(j_n, i_n, True)


def fits(m, k, n, s):
    """Refuse work the chip or this tool can't do, saying why."""
    for name, v in (("M", m), ("K", k), ("N", n)):
        if isinstance(v, bool) or not isinstance(v, int) or not 1 <= v <= MOST:
            raise ValueError(f"{name} must be a whole number from 1 to {MOST}, not {v}. Main memory here holds matrices up to {MOST} x {MOST}.")
    grid = s["GRID"]
    steps = up(m, grid) * up(n, grid) * k
    if steps > MOST_STEPS:
        raise ValueError(f"{m} x {k} x {n} takes at least {steps:,} cycles on a {grid} x {grid} grid, and this follows at most {MOST_STEPS:,}. Use a larger grid or smaller matrices.")


def plan(m, k, n, s) -> dict:
    """The commands, as [(op, x, y, count, rows, cols, ends)], ends being 1 for a tile's first multiply and 2 for its last, and what the next multiply still needs at each place in the list."""
    fits(m, k, n, s)
    grid, quarter = s["GRID"], s["PAD_KB"] * 1024 // s["GRID"] // 4
    depth = min(k, quarter)                                             # the scratchpad is A | A | B | B, so that with 4 banks nothing shares one
    parts, each = up(k, depth), quarter // depth
    i_n, j_n = up(m, grid), up(n, grid)
    work = order_of(i_n, j_n, parts, 2 * each)
    base = {"A": 0, "B": i_n * k * grid, "C": (i_n + j_n) * k * grid}
    if base["C"] + i_n * j_n * grid * grid * 4 > MEMORY:
        raise ValueError(f"These matrices need more than the {MEMORY >> 10} KB of main memory modelled here.")
    uses = defaultdict(list)                                            # when each panel is needed, to give up the one needed last
    for t, (i, j, c) in enumerate(work):
        uses["A", i, c].append(t)
        uses["B", j, c].append(t)
    for v in uses.values():
        v.reverse()
    place = {side: [None] * (2 * each) for side in "AB"}
    row_of = lambda side, slot: (0 if side == "A" else 2 * quarter) + slot // each * quarter + slot % each * depth          # noqa: E731
    out, moved = [], []                                                 # moved: loads since the last command that waited for the mover

    def fetch(t):
        """Load what multiply `t` needs and isn't there. Never over what the one before it, still under way, reads."""
        i, j, c = work[t]
        for side, who in (("A", (i, c)), ("B", (j, c))):
            panel, slots = (side, *who), place[side]
            if panel in slots:
                continue
            now = t and (side, work[t - 1]["AB".index(side)], work[t - 1][2])
            busy = slots.index(now) if t else None                      # its panel is there: that multiply has just been put in the list

            def last(slot, busy=busy, slots=slots):                     # an empty place first, then the panel that is needed last; and rather not in the bank being read
                later = [u for u in uses[slots[slot]] if u >= t] if slots[slot] else []
                return (slots[slot] is None, later[-1] if later else 1 << 40, busy is None or slot // each != busy // each)
            slot = max((x for x in range(len(slots)) if x != busy), key=last)
            slots[slot] = panel
            steps = min(depth, k - c * depth)
            moved.append(panel)
            out.append((LOAD, row_of(side, slot), base[side] + (who[0] * k + c * depth) * grid, steps, 0, 0, 0))
    fetch(0)
    for t, (i, j, c) in enumerate(work):
        a, b = ("A", i, c), ("B", j, c)
        if moved and moved[-1] in (a, b):                               # the mover takes loads in order: only the last can still be under way
            out.append((WAIT, 0, 0, 0, 0, 0, 0))
            moved.clear()
        rows, cols = min(grid, m - i * grid), min(grid, n - j * grid)
        out.append((MUL, row_of("A", place["A"].index(a)), row_of("B", place["B"].index(b)), min(depth, k - c * depth), rows, cols, (c == 0) | (c == parts - 1) << 1))
        for v in (uses[a], uses[b]):
            while v and v[-1] <= t:
                v.pop()
        moved.clear()                                                   # those before this multiply are done or not its own
        if t + 1 < len(work):
            fetch(t + 1)
        if c == parts - 1:
            out.append((STORE, 0, base["C"] + (i * j_n + j) * grid * grid * 4, rows, 0, 0, 0))
            moved.clear()
    out.append((END, 0, 0, 0, 0, 0, 0))
    if len(out) > MOST_COMMANDS:
        raise ValueError(f"This takes {len(out):,} commands, and the chip's list holds {MOST_COMMANDS:,}. Use a larger grid or smaller matrices.")
    return {"commands": out, "base": base, "depth": depth, "ahead": ahead(out), "i_n": i_n, "j_n": j_n}


def ahead(commands) -> list:
    """For each place in the list, what the next multiply from there still needs: 1 sums to be stored first, 2 a load. For the profiler's reasons only."""
    out, sums, loads = [0] * len(commands), False, False
    for at in range(len(commands) - 1, -1, -1):
        op = commands[at][0]
        if op == MUL:
            sums = loads = False
        sums |= op == STORE
        loads |= op in (LOAD, WAIT)
        out[at] = sums | loads << 1
    # a load issued before this place, since the last multiply, is needed too: the tiler only fetches for the next one
    since = False
    for at, c in enumerate(commands):
        since = c[0] == LOAD or since and c[0] != MUL
        if since and c[0] != MUL:
            out[at] |= 2
    return out


def pack(commands) -> bytes:
    """As types.sv has them: 96 bits, the lowest first."""
    return b"".join(struct.pack("<III", cols | rows << 6 | (ends & 1) << 12 | op << 13 | count << 16 | (ends >> 1) << 31, y, x) for op, x, y, count, rows, cols, ends in commands)


def text(c) -> str:
    op, x, y, count, rows, cols, ends = c
    return {LOAD: f"load pad {x}, mem {y}, {count} rows", MUL: f"mul A {x}, B {y}, {count} steps, {rows}x{cols}{('', ', new sums', ', last part', ', a whole tile')[ends]}",
            STORE: f"store mem {y}, {count} rows"}.get(op, NAMES[op])


def panels(matrix, height, width, tiles_n, grid, across) -> bytes:
    """A matrix (row by row) as the panels the chip reads: A by columns within its row tiles, B by rows within its column tiles."""
    out = bytearray()
    for t in range(tiles_n):
        lines = range(t * grid, (t + 1) * grid)
        if across:                                                      # A: one step is a column, `grid` rows high
            got = [matrix[r * width:(r + 1) * width] if r < height else [0] * width for r in lines]
            for step in zip(*got):
                out += bytes(v & 255 for v in step)
        else:                                                           # B: one step is a row, `grid` columns wide
            for r in range(height):
                part = matrix[r * width + t * grid:min((r + 1) * width, r * width + (t + 1) * grid)]
                out += bytes(v & 255 for v in part) + bytes(grid - len(part))
    return bytes(out)
