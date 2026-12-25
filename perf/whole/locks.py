"""Every lock of a run: where it is taken, how long it is held and by which line, who waited for whom, chains of waiting, and locks taken in opposite orders.

moments.h adds up every hold and every wait exactly. A hold is written one by one when somebody waited for the lock, so for each wait it is known who had it, from which
line, and what that thread did meanwhile. A wait during which nobody is seen to hold the lock is left without a name: it had just been let go, or a thread that can't be seen had it.
"""
from __future__ import annotations

import re
import subprocess
from bisect import bisect_left, bisect_right
from collections import Counter, defaultdict
from itertools import product

import parts

from . import moments as M
from . import path as P
from . import records as R

KINDS = {"mutex": "lock", "unfair_lock": "lock", "rwlock": "read-write lock", "cond": "condition", "semaphore": "semaphore"}
READ, TRIED = 1, 4
INTERPRETER = "Python's interpreter lock"
GIL = re.compile(r"(take_gil|drop_gil|create_gil|PyEval_(Acquire|Release|Save|Restore)Thread|_PyEval_\w*(GIL|Thread)\w*)$")
BINS, MOST, LONGEST = 48, 40, 6


class Locks:
    def __init__(self, run, names, at, called, start, wall):
        self.run, self.names, self.at, self.called, self.start, self.wall = run, names, at, called, start, wall
        self.holds, self.hold_ends, self.waits, self.wait_ends, self.named = {}, {}, defaultdict(list), {}, {}
        for p in run.all:
            by = defaultdict(list)
            for h in p.marks.holds:
                by[h[2]].append(h)
            for a, rows in by.items():
                rows.sort(key=lambda h: h[1])
                self.holds[p, a], self.hold_ends[p, a] = rows, [h[1] for h in rows]
            for tid, calls in p.calls.items():
                if tid == p.looker:
                    continue
                for c in calls:
                    if p.kinds.get(c.kind) in KINDS:
                        self.waits[p, tid].append(c)
        self.wait_ends = {k: [c.t1 for c in v] for k, v in self.waits.items()}

    # --- names ---

    def interpreter(self, p, stack) -> bool:
        st = p.stacks.get(stack)
        return bool(st and any(GIL.match(f) for f in self.names[p].functions(st)[:5]))

    def own(self, p, stack) -> bool:
        """The program asked for this lock itself, or through a language's own lock (std::mutex, NSLock), and not a system library for its own needs."""
        st = p.stacks.get(stack)
        for pc in st[0] if st else ():
            path = self.names[p].image(pc)[1]
            if not path.startswith(("/usr/lib/", "/System/")):
                return bool(path)
            f = self.names[p].known.get(pc, [("", "", 0)])[0][0]
            if not (path.startswith(("/usr/lib/libc++", "/usr/lib/swift/")) or re.search(r"Lock|Mutex|Condition|dispatch_(semaphore|group)", f)):
                return False
        return False

    def symbols(self):
        """What the program itself calls the locks that live in its own data."""
        want = defaultdict(set)
        for p in self.run.all:
            for a in {s.a for s in p.marks.sums if s.kind in (M.S_HELD, M.S_WAIT) and s.a}:
                base, path = self.names[p].image(a)
                if path and a - base < 1 << 30 and not path.startswith(("/usr/lib", "/System")):
                    want[path].add((a - base, p, a))
        for path, rows in want.items():
            rows = sorted(rows, key=lambda x: x[0])
            try:
                out = subprocess.run(["/usr/bin/atos", "-o", path, "-l", "0x100000000", *(hex(0x100000000 + x[0]) for x in rows)], capture_output=True, text=True, timeout=30).stdout.splitlines()
            except (OSError, subprocess.TimeoutExpired):
                continue
            said = [re.match(r"(.+?) \(in [^)]*\)(?: \(.*\))?(?: \+ (\d+))?$", x) for x in out]
            if len(said) != len(rows):
                continue
            plain = self.names[rows[0][1]]._rust({i: [(m[1], "", 0)] for i, m in enumerate(said) if m})
            for i, (_, p, a) in enumerate(rows):
                if said[i]:
                    name = plain[i][0][0].split("::")[-1] if "::" in plain[i][0][0] and "(" not in plain[i][0][0] else plain[i][0][0]
                    off = int(said[i][2] or 0)
                    self.named[p, a] = f"{name}+{off}" if off > 64 else name

    def name(self, p, a, line=None) -> str:
        if a in p.marks.lock_names:
            return p.marks.lock_names[a]
        if (p, a) in self.named:
            return self.named[p, a]
        return f"the lock taken at {line[0].rsplit('/', 1)[-1]}:{line[1]}" if line else "a lock without a name"

    # --- who had it ---

    def holders(self, p, a, tid, t0, t1):
        """[(seconds, hold)] that lay over a wait."""
        rows, ends = self.holds.get((p, a), ()), self.hold_ends.get((p, a), ())
        i, out = bisect_right(ends, t0), []
        while i < len(rows) and (rows[i][0] < t1 or i < len(rows) and rows[i][4] & 3 == READ):
            h = rows[i]
            over = min(t1, h[1]) - max(t0, h[0])
            if over > 0 and h[5] != tid:
                out.append((over, h))
            if h[0] >= t1 and i > bisect_left(ends, t1) + 64:
                break
            i += 1
        return out

    def during(self, p, tid, a, b) -> Counter:
        """What a thread did between two times, as (cause, what, line): seconds."""
        rows, out, left = self.run.waits.get((p, tid), []), Counter(), b - a
        ends = self.run.wait_ends.get((p, tid), [])
        i = bisect_right(ends, a)
        while i < len(rows) and rows[i].t0 < b:
            c = rows[i]
            t = min(c.t1, b) - max(c.t0, a)
            cause, item = self.run.meaning(p, c)[:2]
            line = self.at(p, c.stack)
            out[cause, item, line[:2] if line else None] += t
            left -= t
            i += 1
        if left > 0:
            out["compute", "its own work", None] += left
        return out

    def blamed(self, p, tid, t0, t1, file, line) -> dict | None:
        """Who held the lock that a thread waited for at a line, between two times."""
        best = Counter()
        for c in self.waits.get((p, tid), ())[bisect_right(self.wait_ends.get((p, tid), []), t0):]:
            if c.t0 >= t1:
                break
            at = self.at(p, c.stack)
            if at and at[:2] == (file, line):
                a = c.b if p.kinds[c.kind] == "cond" and c.b else c.a
                for over, h in self.holders(p, a, tid, max(t0, c.t0), min(t1, c.t1)):
                    own = self.at(p, h[3])
                    best[h[5], a, own[:2] if own else None] += over
        if not best:
            return None
        (who, a, own), over = best.most_common(1)[0]
        return {"lock": self.name(p, a, own), "thread": self.called.get((p, who)), "file": own[0] if own else None, "line": own[1] if own else None, "seconds": over}

    # --- one row for each lock ---

    def rows(self) -> list:
        self.symbols()
        out, quiet = [], {"locks": set(), "waited": 0.0}
        for p in self.run.all:
            by = defaultdict(lambda: {"held": None, "waited": None, "sites": {}, "inner": None})
            for s in p.marks.sums:
                if s.kind not in (M.S_HELD, M.S_WAIT) or not s.time or self.interpreter(p, s.stack):
                    continue
                if not self.own(p, s.stack):
                    quiet["locks"].add((p, s.a))
                    quiet["waited"] += s.time["total"] / 1e9 if s.kind == M.S_WAIT else 0.0
                    continue
                line = self.at(p, s.stack)
                row = by[s.a or ("many", line and line[:2])]
                what = "held" if s.kind == M.S_HELD else "waited"
                row[what] = parts.merge(row[what], s.time)
                if what == "waited" or s.inner:
                    row["inner"] = p.kinds.get(s.inner) if what == "waited" else row["inner"] or "rwlock"
                site = row["sites"].setdefault(line and line[:2], {"taken": 0, "held": 0.0, "waited": 0.0, "waits": 0})
                site["taken"] += s.time["count"] if what == "held" else 0
                site["waits"] += s.time["count"] if what == "waited" else 0
                site[what] += s.time["total"] / 1e9
            for a, row in by.items():
                waited = row["waited"]["total"] / 1e9 if row["waited"] else 0.0
                if not any(row["sites"]):                       # only the system's libraries take it
                    quiet["locks"].add((p, a))
                    quiet["waited"] += waited
                    continue
                out.append(self.row(p, a, row, waited))
            if (gil := self.gil(p)):
                out.append(gil)
        order = {"condition": 1, "semaphore": 1}
        out.sort(key=lambda r: (order.get(r["kind"], 0), -(r["waited"] or {"total": 0})["total"], -(r["held"] or {"total": 0})["total"]))
        self.quiet = quiet
        return out[:MOST]

    def row(self, p, a, row, waited) -> dict:
        sites = sorted(((k, v) for k, v in row["sites"].items() if k), key=lambda x: (-x[1]["held"], -x[1]["waited"]))
        kind = KINDS.get(row["inner"] or "mutex", "lock")
        by, whiles, waiters, time, wakers, unseen = Counter(), defaultdict(Counter), defaultdict(lambda: [0, 0.0]), [0.0] * BINS, Counter(), 0.0
        late = 0.0
        for (q, tid), calls in self.waits.items():
            if q is not p or isinstance(a, tuple):
                continue
            for c in calls:
                if c.a != a:
                    continue
                line = self.at(p, c.stack)
                w = waiters[self.called.get((p, tid)), line[:2] if line else None]
                w[0] += 1
                w[1] += c.t1 - c.t0
                self.bins(time, c.t0, c.t1)
                if kind in ("condition", "semaphore"):
                    got = p.woke(c.a, c.t1, c.t0 - P.SLOP, tid)
                    if got:
                        wakers[self.called.get((p, got[1]))] += 1
                    continue
                seen = 0.0
                for over, h in self.holders(p, a, tid, c.t0, c.t1):
                    own = self.at(p, h[3])
                    who = self.called.get((p, h[5])), own[:2] if own else None
                    by[who] += over
                    seen += over
                    for what, t in self.during(p, h[5], max(c.t0, h[0]), min(c.t1, h[1])).items():
                        whiles[who][what] += t
                if seen:                                # with a holder seen, the rest is the lock let go and the next thread not yet running
                    late += max(0.0, c.t1 - c.t0 - seen)
                else:
                    unseen += c.t1 - c.t0
        held_by = defaultdict(lambda: [0.0, Counter(), set()])
        for (who, line), t in by.items():
            g = held_by[line]
            g[0] += t
            g[1].update(whiles[who, line])
            g[2].add(who)
        first = sites[0][0] if sites else None
        many = isinstance(a, tuple)
        return {"name": f"many locks, taken at {first[0].rsplit('/', 1)[-1]}:{first[1]}" if many and first else self.name(p, a, first), "kind": kind, "waited": row["waited"], "held": row["held"],
                "busy": min(1.0, row["held"]["total"] / 1e9 / self.wall) if row["held"] and kind == "lock" and not many else None,
                "taken_at": [{"file": f, "line": n, "count": v["taken"], "seconds": v["held"]} for (f, n), v in sites if v["taken"]][:6],
                "held_by": [{"file": line[0] if line else None, "line": line[1] if line else None, "threads": sorted(x for x in whos if x)[:6], "seconds": t,
                             "while": [{"name": what, "cause": cause, "seconds": s, "file": l[0] if l else None, "line": l[1] if l else None} for (cause, what, l), s in did.most_common(4) if s >= 0.01 * t]}
                            for line, (t, did, whos) in sorted(held_by.items(), key=lambda x: -x[1][0])[:6]],
                "waiters": [{"thread": who, "file": line[0] if line else None, "line": line[1] if line else None, "count": n, "seconds": t} for (who, line), (n, t) in sorted(waiters.items(), key=lambda x: -x[1][1])[:8]],
                "woken_by": [{"thread": who, "count": n} for who, n in wakers.most_common(4)], "handed_over": min(late, waited), "holder_unseen": min(unseen, waited), "over_time": [round(x, 9) for x in time] if waited else [], "source": "measured"}

    def bins(self, time, a, b):
        size = self.wall / BINS or 1.0
        a, b = a - self.start, b - self.start
        for i in range(max(0, int(a / size)), min(BINS, int(b / size) + 1)):
            time[i] += max(0.0, min(b, (i + 1) * size) - max(a, i * size))

    def gil(self, p) -> dict | None:
        """The interpreter's lock. Only waiting for it can be seen from outside Python; who had it is the thread that ran meanwhile."""
        tally, by, waiters, time, unseen = None, defaultdict(lambda: [0.0, set()]), defaultdict(lambda: [0, 0.0]), [0.0] * BINS, 0.0
        for (q, tid), calls in self.waits.items():
            if q is not p:
                continue
            one = []
            for c in calls:
                if p.kinds[c.kind] != "cond" or not self.interpreter(p, c.stack):
                    continue
                if one and c.t0 - one[-1][1] < 1e-4:            # it asks again every 5 ms: one wait
                    one[-1][1] = c.t1
                else:
                    one.append([c.t0, c.t1, c.stack])
            for a, b, stack in one:
                tally = parts.add(tally, int((b - a) * 1e9))
                line = self.at(p, stack)
                w = waiters[self.called.get((p, tid)), line[:2] if line else None]
                w[0], w[1] = w[0] + 1, w[1] + b - a
                self.bins(time, a, b)
                who = self.ran(p, tid, a, b)
                if not who:
                    unseen += b - a
                    continue
                looks = p.samples.get(who, [])
                i = bisect_right([s.t for s in looks], b) if len(looks) < 64 else bisect_right(_Times(looks), b)
                line = self.at(p, looks[i - 1].stack) if i and looks[i - 1].t >= a - 0.004 else None
                g = by[line[:2] if line else None]
                g[0] += b - a
                g[1].add(self.called.get((p, who)))
        if not tally:
            return None
        return {"name": INTERPRETER, "kind": "interpreter", "waited": tally, "held": None, "busy": None, "taken_at": [],
                "held_by": [{"file": l[0] if l else None, "line": l[1] if l else None, "threads": sorted(x for x in who if x)[:6], "seconds": t, "while": []} for l, (t, who) in sorted(by.items(), key=lambda x: -x[1][0])[:6]],
                "waiters": [{"thread": who, "file": l[0] if l else None, "line": l[1] if l else None, "count": n, "seconds": t} for (who, l), (n, t) in sorted(waiters.items(), key=lambda x: -x[1][1])[:8]],
                "woken_by": [], "handed_over": 0.0, "holder_unseen": unseen, "over_time": time, "source": "sampled"}

    def ran(self, p, tid, a, b):
        """The thread that had the interpreter: the one that ran meanwhile, when it did clearly more than any other."""
        did = sorted(((self.run.clocks[p, x].at(b) - self.run.clocks[p, x].at(a), x) for x in p.threads() if x not in (tid, p.looker)), reverse=True)
        return did[0][1] if did and did[0][0] > 0 and (len(did) < 2 or did[0][0] > 2 * did[1][0]) else None

    # --- chains ---

    def chains(self) -> list:
        """A waits for B, which waits for C: the ways of waiting that go through more than one lock."""
        out = defaultdict(lambda: [0, 0.0, None])
        for (p, tid), calls in self.waits.items():
            for c in calls:
                if p.kinds[c.kind] == "cond" or c.t1 - c.t0 < 50e-6:
                    continue
                chain, over = self.follow(p, tid, c, c.t0, c.t1, {tid})
                if len(chain) > 2:
                    k = p, tuple((x["lock"], x["file"], x["line"]) for x in chain)
                    g = out[k]
                    g[0], g[1] = g[0] + 1, g[1] + over
                    g[2] = g[2] or chain
        return [{"count": n, "seconds": t, "steps": chain, "source": "measured"} for n, t, chain in sorted(out.values(), key=lambda x: -x[1])[:8]]

    def follow(self, p, tid, c, a, b, seen) -> tuple:
        """The longest chain from one wait: each step is a thread and what it waits for; the last one is what the last holder did."""
        line = self.at(p, c.stack)
        me = {"thread": self.called.get((p, tid)), "lock": self.name(p, c.a, line), "file": line[0] if line else None, "line": line[1] if line else None}
        best, most = [me], b - a
        for over, h in self.holders(p, c.a, tid, a, b):
            who = h[5]
            if who in seen or len(seen) > 10:
                continue
            lo, hi = max(a, h[0]), min(b, h[1])
            ends = self.wait_ends.get((p, who), [])
            i, rows = bisect_right(ends, lo), self.waits.get((p, who), [])
            sub, t = None, 0.0
            while i < len(rows) and rows[i].t0 < hi:
                d = rows[i]
                i += 1
                x, y = max(lo, d.t0), min(hi, d.t1)
                if p.kinds[d.kind] != "cond" and y - x > 20e-6:
                    got, long = self.follow(p, who, d, x, y, seen | {who})
                    if (len(got), long) > (len(sub or ()), t):
                        sub, t = got, long
            if sub is None:
                did = self.during(p, who, lo, hi).most_common(1)
                own = did[0][0][2] or (self.at(p, h[3]) or (None, None))[:2] if did else (None, None)
                sub, t = [{"thread": self.called.get((p, who)), "lock": None, "does": did[0][0][1] if did else None, "file": own[0], "line": own[1]}], over
            if (len(sub) + 1, t) > (len(best), most if len(best) > 1 else 0.0):
                best, most = [me, *sub], t
        return best, most

    # --- opposite orders ---

    def orders(self) -> list:
        """Rings of locks that threads took in different orders: each holds one and asks for the next. They need not have met in this run."""
        out = []
        for p in self.run.all:
            def life(a, t, p=p):
                return a, bisect_right(sorted(p.marks.gone.get(a, ())), t)       # another lock can come to live at the same address
            edges = defaultdict(list)
            for t, a, stack, mode, held, tid in p.marks.orders:
                if self.interpreter(p, stack):
                    continue
                to, before = life(a, t), [(life(x, t), s, m) for x, s, m in held]
                for x, s, m in before:
                    if x != to:
                        edges[x, to].append({"tid": tid, "first": s, "then": stack, "reads": m & 3 == READ and mode & 3 == READ, "gates": {g for g, _, _ in before if g != x}})
            next_ = defaultdict(set)
            for x, y in edges:
                next_[x].add(y)
            for ring in rings(next_):
                got = self.ring(p, ring, [edges[ring[i], ring[(i + 1) % len(ring)]] for i in range(len(ring))])
                if got:
                    out.append(got)
        return sorted(out, key=lambda r: (not r["threads"] > 1, len(r["locks"])))[:20]

    def ring(self, p, ring, ways) -> dict | None:
        best = None
        for some in product(*(w[:6] for w in ways)):
            if all(e["reads"] for e in some) or set.intersection(*(e["gates"] - set(ring) for e in some)):
                continue                                # readers let each other in; a third lock held by all of them keeps them apart
            n = len({e["tid"] for e in some})
            if best is None or n > best[0]:
                best = n, some
        if not best:
            return None
        n, some = best
        steps, lines = [], {}
        for x, e in zip(ring, some):
            first, then = self.at(p, e["first"]), self.at(p, e["then"])
            lines[x] = first
            steps.append({"thread": self.called.get((p, e["tid"])), "file": then[0] if then else None, "line": then[1] if then else None, "held_since": {"file": first[0] if first else None, "line": first[1] if first else None}})
        if not any(s["file"] for s in steps):
            return None                                 # wholly inside the system's libraries
        names = [self.name(p, x[0], lines[x]) for x in ring]
        for i, s in enumerate(steps):
            s["holds"], s["asks"] = names[i], names[(i + 1) % len(names)]
        return {"locks": names, "threads": n, "steps": steps, "source": "measured",
                "said": "Two threads doing this at the same moment would wait for each other for ever." if len(names) == 2 and n > 1 else
                f"{len(names)} threads doing this at the same moment would wait for each other for ever." if n > 1 else
                "One thread took them in both orders. That is safe only while no other thread runs the same code."}


class _Times:
    def __init__(self, rows):
        self.rows = rows

    def __len__(self):
        return len(self.rows)

    def __getitem__(self, i):
        return self.rows[i].t


def rings(next_, longest=LONGEST, most=200) -> list:
    """The simple cycles of a graph, each once, beginning with its smallest member."""
    out, tries = [], 0
    for start in sorted(next_):
        todo = [(start, (start,))]
        while todo and len(out) < most and tries < 200_000:
            at, way = todo.pop()
            for y in next_.get(at, ()):
                tries += 1
                if y == start and len(way) > 1:
                    out.append(list(way))
                elif y > start and y not in way and len(way) < longest:
                    todo.append((y, (*way, y)))
    return out


def explain(run, names, at, called, start, wall) -> tuple:
    """(the record's `locks` or None, the helper that knows who held what)."""
    k = Locks(run, names, at, called, start, wall)
    rows, orders = k.rows(), k.orders()
    if not rows and not orders:
        return None, k
    return {"rows": rows, "chains": k.chains(), "orders": orders, "system": {"locks": len(k.quiet["locks"]), "waited": k.quiet["waited"]}}, k
