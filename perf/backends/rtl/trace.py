"""Turns a recording into an account: every cycle of every issuing unit is work or one named wait, and every instruction in the window
has its stages. The description says what the signals mean; nothing here knows a design."""
from __future__ import annotations

import array
import sys
from bisect import bisect_right
from collections import defaultdict
from pathlib import Path

from .design import CALLS, Design, fill

WINDOW = 20_000                 # the most cycles of instructions and wide signals kept at once
SAVE = 4_096                    # how often the first reading keeps the state of the signals, so that a later one can begin there
EARLY = 2_000                   # how far before the window an instruction in it may have been fetched
UNKNOWN = -1                    # no rule of the description fits: this becomes `unexplained`


def entries(file, start=0, end=None):
    """The recorded changes as numbers, three to a change: cycle, signal and word, value. `start` and `end` count numbers."""
    a = array.array("I")
    with open(file, "rb") as f:
        f.seek(start * 4)
        a.frombytes(f.read(-1 if end is None else (end - start) * 4))
    if sys.byteorder == "big":
        a.byteswap()
    return a


def after(rows, x, column) -> int:
    """bisect_right by one column. Its own key= came with Python 3.10, and the explorer runs on 3.9."""
    lo, hi = 0, len(rows)
    while lo < hi:
        mid = (lo + hi) // 2
        if x < rows[mid][column]:
            hi = mid
        else:
            lo = mid + 1
    return lo


def between(segments, lo, hi) -> list:
    """The waits that touch the cycles from lo up to hi, from a list in order."""
    return segments[after(segments, lo, 1):after(segments, hi - 1, 0)]


class Account:
    """What happened in a run.

    issuers  [{unit, slot, kind, parent, at, segments: [(start, end, rule, pc)], ...}]. rule is ("work"|"waits"|"idle", number) or UNKNOWN
    rows     instructions that were in the pipeline in the window: {id, issuer, tag, pc, marks: [(cycle, stage, end)], waits: [(start, end, rule, by)]}
    """

    def __init__(self, d: Design, cycles, window):
        self.design, self.cycles, self.window = d, cycles, window
        self.issuers, self.rows, self.parts, self.moves, self.limits = [], [], [], [], []
        self.saved = []                                                 # [(cycle, where in the recording, the signals' values before it)]

    def around(self, start, end) -> tuple:
        """The nearest saved state at or before `start`, and where in the recording a reading up to `end` may stop."""
        first = max(0, after(self.saved, start, 0) - 1)
        last = after(self.saved, end, 0)
        return self.saved[first], self.saved[last][1] if last < len(self.saved) else None


def generated(d: Design, issuers, stages, counters) -> str:
    """One Python function for one state of the signals, written out from the description, so a long run is read quickly."""
    s, out = d.get("ISSUE"), ["def step(v, n, k, seen, wait, mark, add):"]
    for i, at in enumerate(issuers):
        def c(text, at=at):
            return d.code(text, at)
        valid = c(s.get("valid", s["alive"]))
        out.append(f"  if {c(s['fires'])}:")
        for j, r in enumerate(s["work"]):
            out.append(f"    {'if' if not j else 'elif'} {c(r['when'])}: r = {j}")
        out += ["    else: r = -1", f"    seen({i}, n, k, 0, r, {c(s['pc'])}, {c(s['tag'])}, {c(s['active']) if 'active' in s else 1})"]
        for name, test in (("waits", f"elif {c(s['alive'])}:"), ("idle", "else:")):
            out.append("  " + test)
            for j, r in enumerate(s[name]):
                out.append(f"    {'if' if not j else 'elif'} {c(r['when'])}: r = {j}; b = {c(r['by']) if r.get('by') else 0}")
            out.append("    else: r = -1; b = 0")
            code = 1 if name == "waits" else 2
            out.append(f"    wait({i}, n, k, {code}, r, {c(s['pc'])} if {valid} else -1, {c(s['tag'])} if {valid} else -1, b)" if code == 1 else f"    wait({i}, n, k, 2, r, -1, -1, 0)")
    for i, (at, t) in enumerate(stages):
        out.append(f"  if {d.code(t['at'], at)}: mark({i}, n, {d.code(t['tag'], at)}, {d.code(t['pc'], at) if t.get('pc') else -1})")
    for i, (at, text) in enumerate(counters):
        out += [f"  x = {d.code(text, at)}", f"  if x: add({i}, x, k)"]
    return "\n".join(out) + "\n"


def account(d: Design, file, cycles, window=(0, WINDOW), whole_run=None) -> Account:
    """Read a recording. With `whole_run`, an account of the same one, only the window is read and the rest is taken from there."""
    a = Account(d, cycles, (max(0, window[0]), min(cycles, window[1])))
    s = d.get("ISSUE")
    issuers = d.places(s["unit"], s["fires"])
    stages = [(at, t) for t in d.get("STAGES") for at in d.places(t["at"], t["tag"])]
    counters, kinds = [], []
    for kind, table, text in (("part", d.get("PARTS", []), "busy"), ("move", d.get("MOVES", []), "bytes")):
        for t in table:
            for at in d.places(t.get("unit", ""), t.get("from", ""), t.get("to", ""), t[text]):
                counters.append((at, t[text]))
                kinds.append((kind, t, at))
                before = [f"not ({t[text]})"]                           # a part's rules hold when it isn't busy, and the first that is true counts
                for r in t.get("waits", ()) if kind == "part" else ():
                    counters.append((at, " and ".join([*before, f"({r['when']})"])))
                    kinds.append(("wait", r, at))
                    before.append(f"not ({r['when']})")
    for t in d.get("LIMITS", []):
        for at in d.places(t.get("each", t.get("all"))):
            counters.append((at, t.get("each", t.get("all"))))
            kinds.append(("limit", t, at))
    sums, used = [0] * len(counters), [0] * len(counters)
    for at in issuers:
        a.issuers.append({"unit": fill(s["unit"], at), "slot": fill(s["slot"], at), "kind": s["kind"], "parent": fill(s.get("parent") or "chip", at), "at": at,
                          "segments": [], "issues": [], "lanes": 0, "alive": 0})
    lo, hi = a.window
    rows: dict = {}
    which = [next((i for i, x in enumerate(issuers) if all(x.get(k) == v for k, v in at.items())), 0) for at, _ in stages]
    whole = [len(at) == len(issuers[0]) for at, _ in stages]            # the stage says which issuer the instruction belongs to
    together = s.get("tags") == "global"                                # a tag is used once in the whole design, not once in each issuer

    def seen(i, n, k, group, r, pc, tag, active):
        u = a.issuers[i]
        for j in range(k):
            u["issues"].append((n + j, r, pc, active))
        u["lanes"] += active * k
        u["alive"] += k

    def wait(i, n, k, group, r, pc, tag, by):
        u = a.issuers[i]
        if group == 1:
            u["alive"] += k
        seg = u["segments"]
        if seg and seg[-1][1] == n and seg[-1][2:] == (group, r, pc, tag, by):
            seg[-1] = (seg[-1][0], n + k, *seg[-1][2:])
        else:
            seg.append((n, n + k, group, r, pc, tag, by))

    def mark(i, n, tag, pc):
        at, t = stages[i]
        key = (0 if together else which[i], tag)
        n += t.get("after", 0)
        row = rows.get(key)
        if row is None:
            if not lo - EARLY <= n < hi:
                return
            row = rows[key] = {"issuer": which[i], "tag": tag, "pc": pc, "marks": {}, "waits": []}
        if pc >= 0 and row["pc"] < 0:
            row["pc"] = pc
        if whole[i]:
            row["issuer"] = which[i]
        if t["name"] not in row["marks"]:
            row["marks"][t["name"]] = (n, bool(t.get("end")))

    def add(i, x, k):
        sums[i] += x * k
        used[i] += k

    space = dict(CALLS)
    exec(compile(generated(d, issuers, stages, counters), f"designs/{d.name}", "exec"), space)  # noqa: S102 - written by translate(), from a checked description
    step = space["step"]
    if whole_run:
        (_, start, v), stop = whole_run.around(lo - EARLY - max((t.get("after", 0) for _, t in stages), default=0), hi)
        v, e, due = list(v), entries(file, start, stop), None
    else:
        v, e, due = [0] * len(d.sites), entries(file), 0
    i, end = 0, len(e)
    while i < end:
        n = e[i]
        if due is not None and n >= due:
            a.saved.append((n, i, list(v)))
            due = n + SAVE
        while i < end and e[i] == n:
            where, x = e[i + 1], e[i + 2]
            ident, word = where & 0xFFFF, where >> 16
            if word:
                v[ident] = v[ident] & ~(0xFFFFFFFF << 32 * word) | x << 32 * word
            else:
                v[ident] = v[ident] & ~0xFFFFFFFF | x
            i += 3
        k = (e[i] if i < end else cycles) - n
        if k > 0:
            step(v, n, k, seen, wait, mark, add)
            # a wait that lasts is one state; a row can still end or start only when something changes
    if whole_run:
        a.issuers, a.parts, a.moves, a.limits, a.saved = whole_run.issuers, whole_run.parts, whole_run.moves, whole_run.limits, whole_run.saved
        kinds = []
    for (kind, t, at), total, on in zip(kinds, sums, used):
        if kind == "part":
            a.parts.append({"unit": fill(t["unit"], at), "kind": t["kind"], "parent": fill(t.get("parent") or "chip", at), "busy": on / cycles if cycles else 0, "waits": []})
        elif kind == "wait":
            a.parts[-1]["waits"].append({"cause": t["cause"], "detail": t["detail"], "share": on / cycles if cycles else 0})
        elif kind == "move":
            a.moves.append({"from": fill(t["from"], at), "to": fill(t["to"], at), "bytes": total, "busy": on / cycles if cycles else 0, "most": t.get("most")})
        else:
            a.limits.append({"reason": t["reason"], "count": total / t.get("per", 1), "shared": "all" in t})
    for i, u in enumerate(a.issuers):
        for x in between(u["segments"], lo, hi):
            if x[5] >= 0:
                row = rows.get((0 if together else i, x[5]))
                if row:
                    row["waits"].append((x[0], x[1], x[2], x[3], x[6]))
    a.rows = sorted((r for r in rows.values() if min(m[0] for m in r["marks"].values()) < hi and max(m[0] for m in r["marks"].values()) >= lo),
                    key=lambda r: (min(m[0] for m in r["marks"].values()), r["tag"]))
    for n, r in enumerate(a.rows):
        r["id"] = n
    return a


def shares(a: Account, slots=None) -> dict:
    """Cycles of each issue slot by (group, rule, pc). A slot starts at most one instruction a cycle. A cycle in which it starts none is
    charged to what the next instruction to start was waiting for in that cycle, because that wait is what kept the slot empty."""
    out = {}
    by_slot = defaultdict(list)
    for u in a.issuers:
        by_slot[u["slot"]].append(u)
    lanes = a.design.get("ISSUE").get("lanes", 1)
    for slot, members in by_slot.items():
        took, off = defaultdict(float), defaultdict(float)              # (group, rule, pc) -> cycles; pc -> cycles lost to lanes that are off
        fired = sorted((n, i, *x) for i, u in enumerate(members) for n, *x in u["issues"])
        starts = [[s[0] for s in u["segments"]] for u in members]
        last_pc = -1

        def charge(u_at, lo, hi):
            """Give the empty cycles lo..hi to that member's own waits."""
            segs = members[u_at]["segments"]
            j, at = max(0, bisect_right(starts[u_at], lo) - 1), lo
            while at < hi:
                if j >= len(segs) or segs[j][0] >= hi:
                    took[(1, UNKNOWN, last_pc)] += hi - at
                    return
                x = segs[j]
                if x[1] <= at:
                    j += 1
                    continue
                if x[0] > at:                                           # it started something itself here, in a cycle shared with another slot
                    took[(1, UNKNOWN, last_pc)] += x[0] - at
                    at = x[0]
                to = min(hi, x[1])
                took[(x[2], x[3], x[4] if x[4] >= 0 else last_pc)] += to - at
                at, j = to, j + 1
        at, i = 0, 0
        while i < len(fired):
            n = fired[i][0]
            j = i
            while j < len(fired) and fired[j][0] == n:
                j += 1
            if n > at:
                charge(fired[i][1], at, n)
            for _, _, r, pc, active in fired[i:j]:                      # normally one
                part = min(1.0, active / lanes) if lanes else 1.0
                work = a.design.get("ISSUE")["work"]
                counts = r >= 0 and work[r]["cause"] == "compute"
                took[(0, r, pc)] += (part if counts else 1.0) / (j - i)
                if counts and part < 1:
                    off[pc] += (1 - part) / (j - i)
                last_pc = pc
            at, i = n + 1, j
        if at < a.cycles:                                               # after the last instruction: whoever was there longest says why
            most = max(range(len(members)), key=lambda m: members[m]["alive"])
            charge(most, at, a.cycles)
        out[slot] = {"took": dict(took), "off": dict(off), "issued": len(fired), "alive": max(u["alive"] for u in members)}
    return out


def signals(d: Design, file, names, start, end, whole_run, window) -> dict:
    """Changes of some signals between two cycles: {name: [[cycle, value], ...]}, the first at `start`. A value over 53 bits is hex text.
    One that is only kept in the window has none before it."""
    (_, at, values), stop = whole_run.around(start, end)
    now = {d.ids[n]: [values[d.ids[n]], []] for n in names}
    e = entries(file, at, stop)
    for i in range(0, len(e), 3):
        n = e[i]
        if n >= end:
            break
        got = now.get(e[i + 1] & 0xFFFF)
        if got is None:
            continue
        word = e[i + 1] >> 16
        got[0] = got[0] & ~(0xFFFFFFFF << 32 * word) | e[i + 2] << 32 * word
        n = max(n, start)
        if got[1] and got[1][-1][0] == n:
            got[1][-1][1] = got[0]
        else:
            got[1].append([n, got[0]])
    out = {}
    for name in names:
        site, first, changes = d.sites[d.ids[name]], values[d.ids[name]], now[d.ids[name]][1]
        if (not changes or changes[0][0] > start) and (not site["window"] or start >= window[0]):
            changes = [[start, first], *changes]
        out[name] = [[n, x if x < 1 << 53 else hex(x)] for n, x in changes]
    return out
