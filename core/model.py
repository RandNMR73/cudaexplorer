"""A loop through the parts of one CPU core, a cycle at a time, with every slot of every cycle accounted for. FORMAT.md says what goes in and what comes out.

It knows no chip: widths, queues, units and latencies come from the chip's `pipeline` and `work`. What it gives is always modelled. It takes the most favourable choice where
nobody knows the real one: the oldest instruction that is ready goes first, to the free unit that can do the least else.
"""
from __future__ import annotations

import heapq
import importlib.util
from pathlib import Path

MOMENTS = ("fetched", "decoded", "renamed", "issued", "done", "retired", "written")
MOST = 200_000                          # cycles: a loop that needs more is cut there, and says so


class Refused(ValueError):
    pass


def _value(part, key, default=None):
    v = part.get(key)
    v = v.get("value") if isinstance(v, dict) else v
    return default if v is None else v


class _Queue:
    """A part that holds instructions from one moment until another."""

    def __init__(self, p):
        self.id, self.name, self.size, self.file = p["id"], p["name"], _value(p, "size"), p.get("file")
        self.takes, (self.frm, self.until) = set(p.get("takes", ["all"])), p["held"]
        self.packs = _value(p, "packs", 1)
        self.next, self.inorder, self.was = p.get("next", []), p.get("order") == "in", 0
        self.width, self.went = _value(p, "width"), 0       # how many may leave in one cycle
        self.used, self.full_cycles, self.lost, self.most, self.over = 0, 0, 0, 0, []
        self.holders = []                                   # numbers of the instructions in it, the oldest first; those that left are dropped when seen

    def need(self, op):
        if self.file:
            return op["writes"].get(self.file, 0) if "all" in self.takes or op["class"] in self.takes else 0
        return 1 if "all" in self.takes or op["class"] in self.takes else 0


class _Unit:
    def __init__(self, p, n, work):
        self.id, self.name, self.takes, self.free = p["id"], p["name"] + (f" {n + 1}" if _value(p, "count", 1) > 1 else ""), set(p.get("takes", [])), 0.0
        self.part, self.rate, self.busy = p["id"], _value(p, "rate"), 0
        self.work = work


def _keeps(op, unit, work):
    """How many cycles one instruction keeps its unit: what the entry says, then what its class says, then the unit's own rate."""
    held = op.get("holds") or _value(work.get(op["class"], {}), "holds")
    return held or op.get("slots", 1) / (op.get("rate") or unit.rate or 1)


def parts(chip, core):
    """The core's parts the model can use, and in words what it had to leave out."""
    mine = [p for p in chip["pipeline"] if p.get("core") == core]
    work = {w["id"]: w for w in chip["work"] if w.get("core") == core}
    left = []
    widths = [p for p in mine if p["kind_of"] == "width" and p["stage"] != "end" and _value(p, "width")]
    if not widths:
        raise Refused("Nobody knows how many instructions a cycle this core takes in, so no slot can be counted.")
    narrow = min(widths, key=lambda p: _value(p, "width"))
    queues, gates = [], []                                  # gates: a place is taken on the way to a unit, not on the way in
    for p in mine:
        if p["kind_of"] != "queue" or "held" not in p:
            continue
        if isinstance(p.get("size"), dict) and p["size"].get("weak"):
            left.append(f"{p['name']}: the only size there is comes from a weak source, so it never stops the core here.")
            continue
        if _value(p, "size") is None and p["held"][0] in ("renamed", "issued"):
            left.append(f"{p['name']}: its size isn't known, so it never stops the core here.")
        if _value(p, "size") is not None and p["held"][0] == "issued":
            gates.append(_Queue(p))
        elif _value(p, "size") is not None and p["held"][0] == "renamed":
            queues.append(_Queue(p))
            if isinstance(p["size"], dict) and p["size"].get("least"):
                left.append(f"{p['name']} holds at least {_value(p, 'size'):,}. The model takes it as exactly that.")
    units = [_Unit(p, n, work) for p in mine if p["kind_of"] == "unit" for n in range(int(_value(p, "count", 1)))]
    for p in mine:
        if p["kind_of"] == "width" and p["stage"] == "end":
            v = p.get("width") or {}
            if _value(p, "width") is None or v.get("least"):
                left.append(f"{p['name']}: only a lower limit is known, so leaving in order never slows the core here.")
    jump = next((_value(p, "width") for p in mine if p["kind_of"] in ("width", "rule", "predictor") and "jump" in p.get("takes", []) and _value(p, "width")), None)
    wrong = next((p for p in mine if p["kind_of"] in ("predictor", "rule") and _value(p, "latency") and "guess" in p["id"]), None)
    line = next((p for p in mine if p["kind_of"] == "queue" and p.get("held") == ["fetched", "decoded"]), None)      # between them: fetch runs ahead of decode, past a taken jump
    fetch = min((_value(p, "width") for p in mine if p["kind_of"] == "width" and p["stage"] == "front" and line and line["id"] in p.get("next", []) and _value(p, "width")), default=None)
    if line and _value(line, "size") is None:
        left.append(f"{line['name']}: its size isn't known. The model gives it room for four cycles of fetching.")
    for p in mine:
        for k in ("width", "latency", "rate", "count"):
            if isinstance(p.get(k), dict) and p[k].get("weak") and p[k].get("value") is not None:
                left.append(f"{p['name']}: this result rests on {_value(p, k):g} {p[k].get('unit', '')}, from a weak source.")
    for w in work.values():
        for k in ("latency", "rate"):
            if isinstance(w.get(k), dict) and w[k].get("weak"):
                left.append(f"{w.get('name', w['id'])}: its {k} is from a weak source.")
    end = next((_value(p, "width") for p in mine if p["kind_of"] == "width" and p["stage"] == "end" and _value(p, "width") and not p["width"].get("least")), None)
    return {"width": int(_value(narrow, "width")), "narrow": narrow["id"], "whole": bool(narrow.get("whole")), "jumps": _value(narrow, "jumps"), "queues": queues, "gates": gates, "units": units, "work": work, "left": left, "jump": jump, "change": next((int(_value(p, "latency")) for p in mine if p["kind_of"] == "rule" and p["id"].endswith("_change") and _value(p, "latency")), 0), "wrong": _value(wrong, "latency") if wrong else None, "end": end,
            "fetch": fetch, "line": _value(line, "size", 4 * int(fetch)) if fetch else None}


class _Even:
    """A latency that isn't whole, given out in whole cycles that come out right on average."""

    def __init__(self):
        self.owed = {}

    def __call__(self, key, v):
        whole = int(v)
        if v == whole:
            return whole
        o = self.owed.get(key, 0.0) + v - whole
        up = o >= 1 - 1e-9
        self.owed[key] = o - 1 if up else o
        return whole + (1 if up else 0)


def run(chip, core, program, turns, keep=(0, 3), settle=0.5, points=360, held=0):
    """`program`: one turn, in program order, each {"class", "uses", "defs"} and, where it matters:
       "latency"  instead of the class's own.             "late"     {register: cycles}: wanted only that much later than the rest
       "late_ones" [registers] that may come as much later as the class's own `late` says
       "removed"  takes a slot and never a unit.          "joined"   goes with the one before and takes nothing of its own
       "place"    (what, first byte, bytes) of a load or store, "moves" how far it goes each turn, "level" (name, latency) where its data comes from
       "taken"    a branch that jumps.                    "wrong"    guessed wrong every so many turns, such as 10
       "turned"   guessed right, but it has lately gone the other way: what follows comes as much later as the chip's rule `change` says
       "each"     [{…}, …] any of these again for turn 0, 1, …, repeated
       "data"     the register a store writes to memory.  "hand"     "steady": a load of one unmoving place, which this core may hand over by name; "named": it always does
       "quick"    [registers] it writes that are ready after one cycle, whatever the rest takes: a pointer that moves on
    `held`: the first load of the first turn takes this many cycles, so the core fills up behind it: how a loop goes on once it has fallen behind.
    `points`: how finely each queue's filling is told: at most so many numbers, each the highest of some cycles.
    `keep`: turns whose instructions are listed one by one, first and count. The slots are those of the settled part, the last `settle` of the turns."""
    if not program:
        raise Refused("There is nothing to run.")
    m, count, even = parts(chip, core), len(program), _Even()
    alone = [p for p in chip["pipeline"] if p.get("core") == core and p["kind_of"] == "unit" and _value(p, "count") is None]
    inorder = next((c.get("order") == "in" for c in chip.get("cores", []) if c.get("id") == core), False)      # nothing starts before all that came earlier has
    rewrite = next((c.get("rewrite") == "waits" for c in chip.get("cores", []) if c.get("id") == core), False)     # writing a register waits for the one who wrote it before
    pairs, mates = _pairs(chip, core, m["left"]) if inorder else None, []      # those that started in this cycle
    W, queues, units, gates = m["width"], m["queues"], m["units"], m["gates"]
    for op in program:
        op.setdefault("writes", {})
        for r in op.get("defs", ()):
            f = "flags" if r == "flags" else "fp" if r[0] == "v" else "int"
            if f not in op["writes"] or op.get("counted") is None:
                op["writes"][f] = op["writes"].get(f, 0) + 1
        op["counted"] = True
        if op.get("late_ones"):                             # the number added, by how much later this core wants it
            op["late"] = {r: _value(m["work"].get(op["class"], {}), "late", 0) for r in op["late_ones"]}
        if not op.get("removed") and not op.get("joined") and op["class"] not in m["work"] and op.get("latency") is None:
            raise Refused(f"Nobody knows what {op['class']} costs on this core, and the loop has it: {op.get('text', '')}")
        if not op.get("removed") and not op.get("joined") and not any(op["class"] in u.takes for u in units):
            raise Refused(f"No unit of this core is known to take {op['class']}: {op.get('text', '')}")
    total = count * turns
    behind = {}                                             # scheduler id: its units, and unit classes that have no scheduler
    for q in queues:
        if q.until == "issued" and q.next:
            behind[q.id] = q
    later_ = _value(m["work"].get("handover_later", {}), "latency")      # a load renamed in a later cycle than its store: FORMAT.md
    # state of each instruction, by its number
    made = {}                                               # register: number of the instruction that writes it last
    S = [None] * (2 * total)                                # the second half: the pointer that instruction n - total moves on, which waits for no data
    ready = {}                                              # class: heap of (number)
    later = []                                              # (cycle, number): its operands are there then
    ends = []                                               # (cycle, number): done then
    stores = {}
    groups, group_of, group_left = 0, 0, 0
    rob = next((q for q in queues if q.until == "retired" and "all" in q.takes), None)
    buffer, fetched, front_free, front_why, waits_for = [], 0, 0, "start", None
    head, cycle, first = 0, 0, None
    lost, rows, by_op, marks = [], [], {}, {}
    settled_at = int(total * (1 - settle)) // count * count
    waiting = {}                                            # producer: [consumers]

    def root(n, deep=0):
        """What number n is held up by, followed down to something that is running or waits for a unit."""
        s = S[n]
        if s is None or deep > 400:
            return {"kind": "front", "op": None}
        if s["done"] is not None and s["done"] <= cycle:
            return {"kind": "order", "op": s["i"]}
        if s["issued"] is not None:
            return {"kind": "memory" if s["level"] else "result", "op": s["i"], "level": s["level"]}
        if s["missing"]:
            p = max(s["missing"], key=lambda q: (S[q]["done"] is None, S[q]["done"] or 0))
            return root(p, deep + 1)
        if s["ready"] is not None and s["ready"] > cycle:
            return root(s["last"], deep + 1) if s["last"] is not None and s["last"] != n else {"kind": "result", "op": s["i"], "level": None}
        shut = next((q for q in gates if q.need(s["op"]) and q.used >= q.size), None)
        return {"kind": "place", "op": s["i"], "class": shut.name} if shut else {"kind": "unit", "op": s["i"], "class": s["op"]["class"]}

    def is_ready(n, at):
        s = S[n]
        s["ready"] = at
        heapq.heappush(later, (at, n))

    def supplied(n):
        """Operands of n: which aren't there, or when the last one is."""
        s, op = S[n], S[n]["op"]
        late = s["late"] = {r: even((s["i"], r), v) for r, v in (op.get("late") or {}).items()}
        at, last = cycle + 1, None
        for r in op.get("uses", ()):
            p = made.get(r)
            if p is None or S[p]["gone"] and S[p]["ready_out"].get(r, S[p]["done"]) <= cycle:
                continue
            s["from"][r] = p
            when = S[p]["ready_out"].get(r, S[p]["done"])
            if when is None:
                s["missing"].add(p)
                waiting.setdefault(p, []).append(n)
            elif when - late.get(r, 0) > at:
                at, last = when - late.get(r, 0), p
        q = s["store"]
        if q is not None:
            if S[q]["done"] is None:
                s["missing"].add(q)
                waiting.setdefault(q, []).append(n)
            elif S[q]["done"] > at:
                at, last = S[q]["done"], q
        s["at"], s["last"] = at, last
        if not s["missing"]:
            is_ready(n, at)

    def finish(n, when):
        """n's result will be there at `when`: tell those that wait for it."""
        s = S[n]
        s["done"] = when
        for c in waiting.pop(n, ()):
            t = S[c]
            if n not in t["missing"]:
                continue
            t["missing"].discard(n)
            for r, p in t["from"].items():
                if p == n:
                    w = s["ready_out"].get(r, when) - t["late"].get(r, 0)
                    if w > t["at"]:
                        t["at"], t["last"] = w, n
            if t["store"] == n and when > t["at"]:
                t["at"], t["last"] = when, n
            if not t["missing"]:
                is_ready(c, max(t["at"], cycle))

    def release(n, moment):
        s = S[n]
        for q, need in s["holds"].get(moment, ()):
            q.used -= need

    def all_or_none():
        """On a core whose groups enter whole: the queue that hasn't room for all of the next group, or None."""
        want, left, places = {}, group_left, 0
        for n in buffer:
            op = program[n % count]
            if op.get("joined"):
                continue
            places += 1
            if places > W:
                break
            for q in queues:
                if q is rob and q.packs > 1:
                    need = 1 if left <= 0 or op["class"] in ("load", "store", "atomic") else 0
                    left = 0 if op["class"] in ("branch", "jump") else (q.packs if need else left) - 1
                else:
                    need = 0 if op.get("removed") and q.until == "issued" or q.id in behind and len([1 for x in behind.values() if x.need(op)]) > 1 else q.need(op)
                want[q.id] = want.get(q.id, 0) + need
                if need and q.used + want[q.id] > q.size:
                    return q
        return None

    def comes(op, r, p):
        """In order: when `op` can have r from p, or None; and the line of `feeds` that says so. What p itself does later, it hands on later by every way."""
        when = S[p]["ready_out"].get(r, S[p]["done"])
        if when is not None and p < total and not S[p].get("removed") and S[p]["issued"] is not None:
            feed = next((f for f in m["work"].get(S[p]["op"]["class"], {}).get("feeds", []) if op["class"] in f["to"] or f["to"] == ["all"]
                         if f.get("as") in (None, "data" if op["class"] not in ("load", "store") or r == op.get("data") else "address")), None)
            if feed and _value(feed, "latency") is not None:
                return S[p]["issued"] + S[p]["later"] + _value(feed, "latency"), feed
        return when, None

    def later_by(op):
        """In order: how many cycles later than its class says the results of `op` are ready, when it starts now on an operand that came by a feed with `later`."""
        out = 0
        for r in op.get("uses", ()):
            p = made.get(r)
            when, feed = comes(op, r, p) if p is not None else (None, None)
            n = _value(feed, "later", 0) if feed else 0
            if n and cycle + (op.get("late") or {}).get(r, 0) < when + n:
                out = max(out, n)
        return out

    def held_up(op):
        """In order: the reason why this one can't start in this cycle, or None."""
        late = op.get("late") or {}
        for r in (*op.get("uses", ()), *(op.get("defs", ()) if rewrite else ())):
            p = made.get(r)
            if p is None:
                continue
            when, _ = comes(op, r, p)
            if when is None or when - late.get(r, 0) > cycle:
                at = root(p)
                return "wait:result", "result" if at["kind"] == "order" else at["kind"], S[p]["i"], at.get("level") or S[p]["op"]["class"]
        if not any(q.need(op) for q in behind.values()) and not any(op["class"] in u.takes and u.free < cycle + 1 - 1e-9 for u in units):
            return "wait:unit", "unit", program_at(op), op["class"]
        if pairs and mates and not pairs(mates, op):
            return "wait:pair", "pair", program_at(op), op["class"]
        return None

    def program_at(op):
        return buffer[0] % count if buffer else None

    while head < total and cycle < MOST:
        # done, and leaving in order
        while ends and ends[0][0] <= cycle:
            release(heapq.heappop(ends)[1], "done")
        gone = 0
        while head < total and S[head] and S[head]["done"] is not None and S[head]["done"] <= cycle and S[head]["renamed"] < cycle and (m["end"] is None or gone < m["end"]):
            s = S[head]
            if rob and rob.packs > 1:                       # a group leaves whole
                g, j = s["group"], head
                while j < total and S[j] and S[j]["group"] == g:
                    if S[j]["done"] is None or S[j]["done"] > cycle:
                        g = None
                        break
                    j += 1
                if g is None or (j < total and S[j] is None and group_of == s["group"] and group_left > 0 and buffer and s["renamed"] >= cycle - 1):
                    break
                for k in range(head, j):
                    S[k]["retired"], S[k]["gone"] = cycle, True
                    release(k, "retired")
                    release(k, "written")
                rob.used -= 1
                if group_of == s["group"]:
                    group_left = 0                          # nothing more joins a group that has left
                head = j
            else:
                s["retired"], s["gone"] = cycle, True
                release(head, "retired")
                release(head, "written")
                head += 1
            gone += 1
        for q in queues:
            q.went = 0
            q.was = q.used                                  # an in-order core sees a place that is left this cycle in the next one
        # to the units, the oldest that is ready first
        while later and later[0][0] <= cycle:
            _, n = heapq.heappop(later)
            heapq.heappush(ready.setdefault((S[n]["sched"], S[n]["op"]["class"]), []), n)
        free = [u for u in units if u.free < cycle + 1 - 1e-9]
        while free and ready:
            pick = None
            for (sched, k), heap in ready.items():
                if heap and (pick is None or heap[0] < pick[0]):
                    shut = next((q for q in gates if ("all" in q.takes or k in q.takes) and q.used >= q.size), None)
                    if shut:
                        S[heap[0]]["shut"] = shut.name
                        continue
                    if sched is not None and behind[sched].width and behind[sched].went >= behind[sched].width:
                        continue
                    if sched is not None and behind[sched].inorder:
                        line = behind[sched].holders
                        while line and S[line[0]]["issued"] is not None:
                            line.pop(0)
                        if line and line[0] != heap[0]:
                            continue                        # it isn't at the head of its queue
                    may = [u for u in free if k in u.takes and (sched is None or u.part in behind[sched].next)]
                    if may:
                        pick = (heap[0], (sched, k), min(may, key=lambda u: len(u.takes)))
            if not pick:
                break
            n, key, u = pick
            heapq.heappop(ready[key])
            if not ready[key]:
                del ready[key]
            s, op = S[n], S[n]["op"]
            s["issued"], s["unit"] = cycle, u.name
            for q in gates:
                if q.need(op):
                    q.used += 1
                    q.most = max(q.most, q.used)
                    s["holds"].setdefault(q.until, []).append((q, 1))
            if key[0] is not None:
                behind[key[0]].went += 1
            u.free = max(u.free, cycle) + _keeps(op, u, m["work"])
            u.busy += 1
            free = [x for x in free if x.free < cycle + 1 - 1e-9]
            lat = s["latency"]
            for r in op.get("quick", ()):
                s["ready_out"][r] = cycle + 1
            finish(n, cycle + lat + (op.get("slots", 1) - 1) // max(1, sum(op["class"] in x.takes for x in units)))
            heapq.heappush(ends, (s["done"], n))
            release(n, "issued")
        # in: names, places and registers
        mates.clear()
        used, why = 0, all_or_none() if m["whole"] else None
        passed = 0
        while buffer and why is None and (used < W and not (m["jumps"] and passed >= m["jumps"]) or buffer[0] and program[buffer[0] % count].get("joined")):     # one that is joined comes with the one before it
            n = buffer[0]
            op = _at(program[n % count], n // count)
            if op.get("joined") and n:
                keeps = [q for q in queues if q.until == "retired" and "all" not in q.takes and not q.file and q.need(op)] if op["class"] in ("branch", "jump") else []
                full = next((q for q in keeps if q.used >= q.size), None)
                if full:                                    # one place at decode for both, but the way back is still kept
                    why = full
                    break
                S[n] = _state(n, count, op, cycle, 0)
                for q in keeps:
                    q.used += 1
                    q.most = max(q.most, q.used)
                    q.holders.append(n)
                    S[n]["holds"].setdefault("retired", []).append((q, 1))
                if op["class"] in ("branch", "jump"):
                    group_left = 0
                p = S[n - 1]
                S[n].update(done=p["done"], group=p["group"], joined=True, issued=p["issued"])
                if p["done"] is None:
                    S[n]["missing"].add(n - 1)
                    waiting.setdefault(n - 1, []).append(n)
                S[n]["decoded"] = marks.pop(n, cycle)
                for r in op.get("defs", ()):
                    made[r] = n
                buffer.pop(0)
                passed += bool(op.get("taken"))
                if op.get("wrong_now"):
                    waits_for = n
                continue
            starts = False
            block = None
            for q in queues:
                if q is rob and q.packs > 1:
                    starts = group_left <= 0 or op["class"] in ("load", "store", "atomic")
                    if starts and q.used >= q.size:
                        block = q
                        break
                    continue
                need = 0 if op.get("removed") and q.until == "issued" else q.need(op)
                if need and q.until == "issued" and len([1 for x in behind.values() if x.need(op)]) > 1:
                    continue                                # one of several schedulers: chosen below
                if need and (q.was if inorder and not used else q.used) + need > q.size:
                    block = q
                    break
            sched = None
            if inorder and not block and not op.get("removed"):
                block = held_up(op)                         # what it needs isn't there, or its unit is taken
            if not block and not op.get("removed"):
                able = [q for q in behind.values() if q.need(op)]
                if able:
                    sched = min(able, key=lambda q: q.used / q.size)
                    if sched.used + 1 > sched.size:
                        block = min(able, key=lambda q: q.size)
            if block:
                why = block
                break
            buffer.pop(0)
            used += 1
            mates.append(op)
            passed += bool(op.get("taken"))
            s = S[n] = _state(n, count, op, cycle, 0)
            s["decoded"] = marks.pop(n, cycle)
            s["sched"] = sched.id if sched else None
            for q in queues:
                if q is rob and q.packs > 1:
                    if starts:
                        q.used += 1
                        group_of += 1
                        group_left = q.packs
                    group_left = 0 if op["class"] in ("branch", "jump") else group_left - 1
                    s["group"] = group_of
                    q.holders.append(n)
                    continue
                need = 0 if op.get("removed") and q.until == "issued" else q.need(op)
                if not need or q.id in behind and q is not sched:
                    continue
                q.used += need
                s["holds"].setdefault(q.until, []).append((q, need))
                q.holders.append(n)
            for q in queues:
                q.most = max(q.most, q.used)
            place = op.get("place")
            if place:
                place = (place[0], place[1] + op.get("moves", 0) * (n // count), place[2])
                if op["class"] == "load":
                    for far, size, q in reversed(stores.get(place[0], ())):
                        if far < place[1] + place[2] and place[1] < far + size:
                            if not S[q]["gone"]:
                                if later_ is not None and (op.get("hand") == "named" or op.get("hand") == "steady" and S[q]["renamed"] < cycle) and (far, size) == place[1:]:
                                    s["alias"] = S[q].get("data")       # the load is only a new name for the register that was stored
                                    s["handed"] = "named"
                                else:
                                    s["store"] = q
                                    s["handed"] = "waited"
                            break
                elif op["class"] in ("store", "atomic"):
                    s["data"] = made.get(op.get("data"), -1)
                    for r in op.get("quick", ()):           # its pointer moves on as soon as the old one is there, whatever it stores
                        x = S[total + n] = _state(n, count, op, cycle, 1)
                        x.update(copy=True, plus=1)
                        p = made.get(r)
                        if p is not None and S[p]["ready_out"].get(r, S[p]["done"]) is None:
                            x["missing"], x["from"] = {p}, {r: p}
                            waiting.setdefault(p, []).append(total + n)
                        else:
                            x["done"] = max(cycle, S[p]["ready_out"].get(r, S[p]["done"]) if p is not None else 0) + 1
                    row = stores.setdefault(place[0], [])
                    row.append((place[1], place[2], n))
                    if len(row) > 600:
                        del row[:300]
            if not op.get("removed"):
                w = m["work"].get(op["class"], {})
                lat = op.get("latency")
                lat = _value(w, "latency", 1) if lat is None else lat
                if s["store"] is not None:
                    f = _value(m["work"].get("handover", {}), "latency")
                    lat = f if f is not None else lat
                elif op.get("level"):
                    s["level"], lat = op["level"][0], op["level"][1]
                s["latency"] = max(1 if op.get("defs") else 0, even((n % count, "l"), lat))
                if held and op["class"] == "load":
                    s["latency"], held = held, 0
            if op.get("removed"):
                src = [made[r] for r in op.get("uses", ()) if r in made]
                s["issued"] = None
                open_ = [p for p in src if S[p]["done"] is None]
                if open_:                                   # a copy is there when what it copies is
                    s["missing"] = set(open_)
                    s["copy"] = True
                    for p in open_:
                        waiting.setdefault(p, []).append(n)
                    for r in op.get("uses", ()):
                        if r in made:
                            s["from"][r] = made[r]
                else:
                    s["done"] = max([cycle] + [S[p]["done"] for p in src])
            else:
                supplied(n)
                if inorder and not sched:                   # it starts now: there is no queue to wait in
                    later[:] = [x for x in later if x[1] != n]
                    heapq.heapify(later)
                    u = min((u for u in units if op["class"] in u.takes and u.free < cycle + 1 - 1e-9), key=lambda u: len(u.takes))
                    s["ready"] = s["issued"] = cycle
                    s["unit"], u.busy = u.name, u.busy + 1
                    u.free = max(u.free, cycle) + _keeps(op, u, m["work"])
                    s["later"] = later_by(op)
                    finish(n, cycle + s["latency"] + s["later"])
                    heapq.heappush(ends, (s["done"], n))
            for r in op.get("defs", ()):
                made[r] = n
            if s.get("alias") is not None:
                for r in op["defs"]:
                    if r not in op.get("quick", ()):
                        if s["alias"] >= 0:
                            made[r] = s["alias"]
                        else:
                            made.pop(r)
            if S[total + n]:
                for r in op["quick"]:
                    made[r] = total + n
            if op.get("wrong_now"):
                waits_for = n
        # copies whose source got a time
        rows_ = [n for n in _drain(later, S)]
        for n in rows_:
            finish(n, S[n]["ready"] + S[n].get("plus", 0))
        # account for the slots
        cause = None
        if used < W:
            if isinstance(why, tuple):                      # an in-order core: the next one can't start yet
                cause = why
            elif why is not None:
                while why.holders and (S[why.holders[0]]["gone"] or why.until in ("issued", "done") and S[why.holders[0]][why.until] is not None and S[why.holders[0]][why.until] <= cycle):
                    why.holders.pop(0)
                oldest = why.holders[0] if why.holders else head
                at = head
                while why.until != "issued" and at + 1 < total and S[at + 1] and S[at]["done"] is not None and S[at]["done"] <= cycle and S[at + 1]["group"] == S[head]["group"]:
                    at += 1                                 # a group leaves whole, so it waits for the first of it that isn't done
                r = root(oldest if why.until == "issued" else at)
                cause = ("back:" + why.id, r["kind"], r.get("op"), r.get("level") or r.get("class"))
                why.lost += W - used
                why.full_cycles += 1
                if first is None:
                    first = {"queue": why.id, "cycle": cycle}
            elif front_why == "guess":
                cause = ("guess", "guess", S[waits_for]["i"] if waits_for is not None else marks.get("guess"), None)
            else:
                cause = ("front:" + front_why, "front", None, None)
        lost.append((used, cause))
        for q in (*queues, *gates):
            q.over.append(q.used)
        # the front end fills what is empty, until a taken jump
        if waits_for is not None and S[waits_for] and S[waits_for]["done"] is not None:
            front_free = max(front_free, S[waits_for]["done"] + int(round(m["wrong"] or 0)) - 1)
            marks["guess"] = S[waits_for]["i"]
            waits_for = None
            front_why = "guess"
        elif waits_for is not None:
            front_why = "guess"
        if waits_for is None and cycle >= front_free and not _pending(buffer, program, count):
            slots = min(m["fetch"], m["line"] - len(buffer)) if m["fetch"] else W - sum(not program[n % count].get("joined") for n in buffer)
            front_why, jumps, rests = "width", 0, False
            while fetched < total:
                op = _at(program[fetched % count], fetched // count)
                if m["fetch"] or not op.get("joined"):
                    if slots <= 0:
                        break
                    slots -= 1
                buffer.append(fetched)
                marks[fetched] = cycle
                fetched += 1
                if op.get("wrong_now"):
                    front_why = "guess"
                    break
                if op.get("turned") and m["change"]:        # this cycle's group stays whole; the next one comes later
                    rests = True
                if op.get("taken"):
                    jumps += 1
                    if m["jump"] is not None and jumps >= m["jump"]:
                        front_why = "jump"
                        break
            if rests:
                front_free = cycle + 1 + m["change"]
                if front_why != "guess":
                    front_why = "change"
            if fetched >= total and slots > 0:
                front_why = "end"
        cycle += 1
    if head < total:
        m["left"].append(f"Cut after {MOST:,} cycles.")
    held_up_by = {c[3] for _, c in lost if c and c[0] == "wait:unit"} | {s["op"]["class"] for s in S[:total] if s and s["unit"] and not s.get("joined") and s["issued"] > s["ready"] and not s.get("shut")}
    for p in alone:
        if held_up_by & set(p.get("takes", [])):
            m["left"].append(f"{p['name']}: how many there are isn't known. One is taken here, and instructions waited for it, so the real time may be shorter.")
    return _result(m, S[:total], program, count, turns, lost, [*queues, *gates], units, cycle, first, keep, settled_at, points)


def _pairs(chip, core, left):
    """An in-order core's rule for what may start together, from core/pairs.py: a function of those started this cycle and the next one, or None."""
    f = Path(__file__).resolve().parent / "pairs.py"
    if not f.exists():
        return None
    spec = importlib.util.spec_from_file_location("core_pairs", f)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod.rule(chip, core, left)


def _at(op, turn):
    if op.get("each"):
        op = {**op, **op["each"][turn % len(op["each"])]}
    if op.get("wrong") and (turn + 1) % max(1, int(op["wrong"])) == 0:
        op = {**op, "wrong_now": True}
    return op


def _pending(buffer, program, count):
    """A branch guessed wrong is still in the buffer: nothing after it is fetched."""
    return any(_at(program[n % count], n // count).get("wrong_now") for n in buffer) if buffer and any("wrong" in p or "each" in p for p in program) else False


def _drain(later, S):
    """Copies and joined ones among those that became ready: they need no unit and are done at once."""
    out = [x for x in later if S[x[1]].get("copy") or S[x[1]].get("joined")]
    if out:
        keep = [x for x in later if not (S[x[1]].get("copy") or S[x[1]].get("joined"))]
        later[:] = keep
        heapq.heapify(later)
    return [n for _, n in out]


def _state(n, count, op, cycle, lat):
    return {"n": n, "i": n % count, "turn": n // count, "op": op, "decoded": cycle, "renamed": cycle, "ready": None, "issued": None, "done": None, "retired": None, "unit": None, "sched": None, "gone": False, "group": None,
            "holds": {}, "missing": set(), "from": {}, "store": None, "level": None, "last": None, "at": 0, "latency": lat, "later": 0, "late": {}, "ready_out": {}}


def _thin(values, most=360):
    """(cycles a point, the highest in each)."""
    each = max(1, -(-len(values) // most))
    return each, [max(values[i:i + each]) for i in range(0, len(values), each)]


def _result(m, S, program, count, turns, lost, queues, units, cycle, first, keep, settled_at, points):
    W = m["width"]
    end = max((s["retired"] for s in S if s and s["retired"] is not None), default=cycle)
    came = [s["renamed"] for s in S if s]                   # the settled part, from in to in: the end, when nothing more comes, isn't in it
    begin, stop = (came[settled_at], came[-1]) if len(came) > settled_at else (0, len(lost))
    body = lost[begin:stop] or lost
    slots, blame = {"used": sum(u for u, _ in body)}, {}
    for used, cause in body:
        if cause:
            slots[cause[0]] = slots.get(cause[0], 0) + W - used
            blame[cause] = blame.get(cause, 0) + W - used
    life = []
    for n in range(keep[0] * count, min((keep[0] + keep[1]) * count, len(S))):
        s = S[n]
        if not s:
            continue
        waits = []
        if s["renamed"] > s["decoded"] + 1:
            c = next((x for _, x in lost[s["decoded"] + 1:s["renamed"]] if x), None)
            if c:
                waits.append({"moment": "renamed", "cycles": s["renamed"] - s["decoded"] - 1, "kind": c[0], "op": c[2]})
        if s["issued"] is not None and not s.get("joined"):
            if s["last"] is not None and s["ready"] and s["ready"] > s["renamed"] + 1:
                p = S[s["last"] % len(S)]                  # a pointer that moves on stands in the second half: the same instruction
                waits.append({"moment": "ready", "cycles": s["ready"] - s["renamed"] - 1, "kind": "store" if s["store"] == s["last"] else "result", "op": p["i"], "turn": p["turn"], "reg": next((r for r, q in s["from"].items() if q == s["last"]), None)})
            if s["issued"] > (s["ready"] or 0):
                waits.append({"moment": "issued", "cycles": s["issued"] - s["ready"], "kind": "place" if s.get("shut") else "unit", "class": s.get("shut") or s["op"]["class"]})
        if s["retired"] is not None and s["done"] is not None and s["retired"] > s["done"] + 1:
            waits.append({"moment": "retired", "cycles": s["retired"] - max(s["done"], s["renamed"] + 1), "kind": "order"})
        life.append({**{k: s[k] for k in ("i", "turn", "decoded", "renamed", "ready", "issued", "done", "retired", "unit", "level")}, "queue": s["sched"], "waits": waits, "handed": s.get("handed"),
                     "how": "joined" if s.get("joined") else "removed" if s["op"].get("removed") else "run"})
    settled = [s for s in S[settled_at:] if s and s["retired"] is not None]
    per = {}
    for s in settled:
        p = per.setdefault(s["i"], {"i": s["i"], "units": {}, "wait_result": 0, "wait_unit": 0, "wait_place": 0, "in_flight": 0, "n": 0})
        p["n"] += 1
        if s["unit"] and not s.get("joined"):
            p["units"][s["unit"]] = p["units"].get(s["unit"], 0) + 1
            p["wait_result"] += max(0, (s["ready"] or 0) - s["renamed"] - 1)
            p["wait_unit"] += s["issued"] - s["ready"]
        p["wait_place"] += max(0, s["renamed"] - s["decoded"] - 1)
        p["in_flight"] += s["retired"] - s["renamed"]
    for p in per.values():
        for k in ("wait_result", "wait_unit", "wait_place", "in_flight"):
            p[k] = round(p[k] / p["n"], 2)
        for k in p["units"]:
            p["units"][k] = round(p["units"][k] / p["n"], 3)
        del p["n"]
    a, b = settled_at // count, turns
    last_before = S[settled_at - 1]["retired"] if settled_at else 0
    cycles = ((S[-1]["retired"] if S[-1] and S[-1]["retired"] is not None else cycle) - last_before) / max(1, b - a)
    qs = []
    for q in queues:
        each, over = _thin(q.over, points)
        now = q.over[begin:stop] or q.over
        qs.append({"id": q.id, "name": q.name, "size": q.size, "most": max(q.over, default=0), "usual": round(sum(now) / max(1, len(now)), 1), "stopped": sum(1 for _, c in body if c and c[0] == "back:" + q.id), "lost": slots.get("back:" + q.id, 0), "each": each, "over": over})
    return {"kind": "modelled", "width": W, "narrow": m["narrow"], "turns": turns, "instructions": count, "cycles": round(cycles, 3), "total_cycles": end, "settled": [begin, stop], "slots": slots, "slot_total": len(body) * W,
            "because": [{"cause": c[0], "kind": c[1], "op": c[2], "what": c[3], "slots": v} for c, v in sorted(blame.items(), key=lambda x: -x[1])], "queues": qs, "first": first, "life": life,
            "each": [per[i] for i in sorted(per)], "units": [{"id": u.id, "name": u.name, "busy": round(u.busy / max(1, end), 3)} for u in units], "left_out": m["left"]}


def least(chip, core, program):
    """The fewest cycles a turn by each limit alone, the largest first: the width, each group of units, one jump a cycle."""
    m = parts(chip, core)
    n = sum(1 for op in program if not op.get("joined"))
    out = [{"id": m["narrow"], "cycles": n / m["width"], "use": n, "of": m["width"]}]
    need = {}
    for op in program:
        if op.get("removed") or op.get("joined"):
            continue
        rates = [u.rate or 1 for u in m["units"] if op["class"] in u.takes]
        held = op.get("holds") or _value(m["work"].get(op["class"], {}), "holds")       # in the starts of the slowest unit that takes it, so this stays a lower limit
        need[op["class"]] = need.get(op["class"], 0) + (held * min(rates) if held and rates else op.get("slots", 1))
    kinds = list(need)
    for i in range(1, 1 << min(len(kinds), 10)):            # some classes together against all units that take any of them
        some = [k for j, k in enumerate(kinds[:10]) if i >> j & 1]
        us = [u for u in m["units"] if u.takes & set(some)]
        got = sum(u.rate or 1 for u in us)
        if us:
            c = sum(need[k] for k in some) / got
            out.append({"id": "units", "classes": some, "cycles": c, "use": sum(need[k] for k in some), "of": got, "units": sorted({u.part for u in us})})
    best = {}
    for x in out[1:]:                                       # the same units: keep the hardest
        k = tuple(x["units"])
        if k not in best or best[k]["cycles"] < x["cycles"] or best[k]["cycles"] == x["cycles"] and len(best[k]["classes"]) > len(x["classes"]):
            best[k] = x
    out = [out[0], *best.values()]
    if m["jump"] and any(op.get("taken") for op in program):
        out.append({"id": "jump", "cycles": sum(bool(op.get("taken")) for op in program) / m["jump"], "use": 1, "of": m["jump"]})
    return sorted(out, key=lambda x: -x["cycles"])
