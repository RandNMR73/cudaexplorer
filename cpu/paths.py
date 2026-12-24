"""Which way a loop's branches really went, turn by turn: from the marks of one recorded call (memory.py) to the instructions each turn ran, and which guesses were probably wrong.

The outcomes are recorded. The guesses are MODELLED: nobody outside Apple knows its predictor. The one here looks for the longest stretch of earlier outcomes it has seen before and says what
came after it then, as published predictors do, with room for everything. A call that is made again and again brings the same outcomes again, so what fits into the real predictor's memory is taken as
learned: core/chips/ says how much that is, measured.
"""
from __future__ import annotations

import core

LENGTHS = (0, 1, 2, 4, 8, 16, 32, 64)   # outcomes looked back over
JUDGED = 60_000                         # outcomes the guesses are worked out for: a few seconds
LONGEST = 100_000                       # instructions in one turn, before something must be wrong


def targets(ops, index, rows):
    """For each branch, the number in the loop of the instruction it jumps to; None when that is outside."""
    at = {row: i for i, row in enumerate(index)}
    label = {}
    for i, r in enumerate(rows):
        if "label" in r:
            label[r["label"]] = next((at[k] for k in range(i + 1, min(i + 12, len(rows))) if k in at), None) if index[0] - 12 <= i <= index[-1] else None
    return {i: label.get(op.args[-1].strip()) if op.args else None for i, op in enumerate(ops) if op.kind == "branch"}


def conditional(op):
    return op.kind == "branch" and op.name not in ("b", "br", "ret", "bl", "blr")


def walk(ops, index, rows, marks):
    """The turns of the loop: [[(number in the loop, jumped)]], and whether each ended with a jump back. `marks` are (row, fell through) as recorded, in order."""
    to, here = targets(ops, index, rows), {index[i] for i, op in enumerate(ops) if conditional(op)}
    marks = [m for m in marks if m[0] in here]
    turns, turn, i, k = [], [], 0, 0
    while True:
        op, jumped = ops[i], False
        if op.kind == "branch":
            if conditional(op):
                if k >= len(marks):
                    return turns                            # the last turn isn't whole
                if marks[k] != (index[i], False):           # came in somewhere else than at the top: go on from the next turn
                    k, turn, i = k + 1, [], 0
                    continue
                jumped = not (k + 1 < len(marks) and marks[k + 1] == (index[i], True))
                k += 1 if jumped else 2
            else:
                jumped = True
        turn.append((i, jumped))
        goal = to.get(i) if jumped else i + 1
        if jumped and goal == 0 or goal is None or goal >= len(ops):
            turns.append(turn)
            turn, goal = [], 0
        if len(turn) > LONGEST:
            raise core.Refused("One turn of this loop runs over 100,000 instructions. Choose a loop inside it.")
        i = goal


class Guesser:
    """The longest history seen before decides, by what came after it the last few times."""

    def __init__(self):
        self.seen, self.past = [{} for _ in LENGTHS], 1

    def guess(self, where, way):
        """Whether it would have been guessed right; and learns it."""
        keys = [(where, self.past & (1 << n) - 1) for n in LENGTHS]
        said, sure = True, 0                                # a new branch: loops jump
        for table, key in zip(reversed(self.seen), reversed(keys)):
            c = table.get(key)
            if c is not None and abs(2 * c - 7) > sure:
                said, sure = c > 3, abs(2 * c - 7)
                if sure >= 3:                               # the longest that has gone one way twice more than the other. One met once says little
                    break
        for table, key in zip(self.seen, keys):
            c = table.get(key)
            table[key] = (4 if way else 3) if c is None else min(7, c + 1) if way else max(0, c - 1)
        self.past = (self.past << 1 | way) & (1 << LENGTHS[-1]) - 1
        return said == way


def wrong(ops, turns, room=None):
    """({(turn, place in the turn)} guessed wrong, in words how that was decided). `room`: how many outcomes the core's predictor was seen to remember."""
    all_ = [(t, p, i, j) for t, turn in enumerate(turns) for p, (i, j) in enumerate(turn) if conditional(ops[i])]
    some, g = all_[:JUDGED], Guesser()
    first = {(t, p) for t, p, i, j in some if not g.guess(i, j)}
    if room and len(all_) <= room and len(all_) <= JUDGED:
        for _ in range(3):                                  # the calls before the one that counts
            last = {(t, p) for t, p, i, j in some if not g.guess(i, j)}
        return last, len(some), (f"A call has {len(all_):,} outcomes and is made again and again. This core remembers at least {room:,}, so they are taken as learned: {len(last):,} wrong guesses are left.")
    return first, len(some), (f"{len(first) / max(1, len(some)):.1%} of {len(some):,} outcomes would be guessed wrong by a predictor that looks back over {LENGTHS[-1]} outcomes and meets them for the first time, "
                              "as this core can't remember them all from one call to the next.")


def turned(ops, turns, within):
    """{(turn, place in the turn)} of the branches that went the other way `within` turns ago or less, or do now."""
    last, since, out = {}, {}, set()
    for t, turn in enumerate(turns):
        for p, (i, jumped) in enumerate(turn):
            if conditional(ops[i]):
                since[i] = 0 if last.get(i, jumped) != jumped else since.get(i, within) + 1
                last[i] = jumped
                if since[i] < within:
                    out.add((t, p))
    return out


def windows(turns, most):
    """Which turns to model: all of them when they fit into `most` instructions, else four stretches from all over the call."""
    if sum(map(len, turns)) <= most:
        return list(range(len(turns)))
    out, parts = [], 4
    for w in range(parts):
        t, room = len(turns) * w // parts, most // parts
        while t < len(turns) * (w + 1) // parts and room >= len(turns[t]):
            out.append(t)
            room -= len(turns[t])
            t += 1
    return out
