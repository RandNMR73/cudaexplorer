"""Cycle by cycle: a few turns of one loop, with when each instruction could start, what it waited for, and when it ran.

The schedule is MODELLED: nothing here watched the core. For an Apple chip it is a small out-of-order core with that chip's own measured
latencies and widths (costs/, from the CPU profiler's calibrate.c). For other chips it is llvm-mca with LLVM's table. Both take every load as
a first-cache hit and every branch as predicted. `compare` puts a measured run beside it.
"""
from __future__ import annotations

import bisect
import json
import math
import re
from pathlib import Path

import arm64
import core
import deep

HERE = Path(__file__).resolve().parent
OWN = "measured-costs"
WINDOW = 630
# not measured by calibrate.c: said on the view as assumed
ASSUMED = {"window": (WINDOW, "instructions in flight. Apple doesn't publish it; the CPU profiler uses this number, and nothing here measured it"),
           "imul": (2, "whole-number multiply units"), "branch": (2, "branch units")}
NAMES = {"int": "whole-number unit", "imul": "multiply unit", "branch": "branch unit", "fp": "floating-point unit", "fdiv": "divider", "sdiv": "whole-number divider",
         "load": "load unit", "store": "store unit", "atomic": "atomic unit"}


def costs():
    """This Mac's measured costs, or None for a chip nobody calibrated."""
    chip = str(core.machine()["cpu"])
    slug = re.sub(r"\W+", "_", chip.lower())
    for f in (HERE.parent / f"perf/backends/cpu/costs/{slug}.json", HERE / f"costs/{slug}.json"):
        if f.exists():
            return {**json.loads(f.read_text()), "file": str(f.relative_to(HERE.parent))}
    return None


def _clean(x):
    """A measured cost within 3% of a whole number is that number: the rest is the measuring."""
    return float(round(x)) if round(x) and abs(x / round(x) - 1) < 0.03 else x


def machine(c):
    """The core to schedule on: latencies, whole units of each kind with how long one instruction holds one, and the width."""
    lat = {k: _clean(v) for k, v in c["lat"].items()} | {"zero": 0.0, "atomic": _clean(c["atomic"])}
    units = {}
    for k in ("int", "fp", "load", "store", "fdiv", "sdiv"):
        rate = c["ports"][k]
        units[k] = {"count": max(1, round(rate)), "hold": 1.0 if rate > 0.9 else _clean(1 / rate), "kind": "measured", "rate": round(rate, 2)}
    for k in ("imul", "branch"):
        units[k] = {"count": ASSUMED[k][0], "hold": 1.0, "kind": "assumed", "rate": None}
    units["atomic"] = {"count": 1, "hold": lat["atomic"], "kind": "measured", "rate": round(1 / c["atomic"], 3)}
    return {"lat": lat, "units": units, "width": round(c["ports"]["width"]), "width_rate": round(c["ports"]["width"], 2), "window": WINDOW}


# ---------------------------------------------------------------- the schedule

class _Pipe:
    """One unit's time, as intervals. A younger instruction may use a gap an older one left."""

    def __init__(self):
        self.starts, self.busy = [], []

    def fit(self, t, hold):
        i = bisect.bisect_right(self.starts, t)
        if i and self.busy[i - 1][1] > t + 1e-9:
            t = self.busy[i - 1][1]
        while i < len(self.busy) and self.starts[i] < t + hold - 1e-9:
            t = max(t, self.busy[i][1])
            i += 1
        return t

    def take(self, t, hold, step):
        i = bisect.bisect_right(self.starts, t)
        self.starts.insert(i, t)
        self.busy.insert(i, (t, t + hold, step))


class _Values:
    """What each register holds, as a name and a distance, so two address expressions can be told to be one place."""

    def __init__(self):
        self.now, self.known = {}, {}

    def of(self, r):
        return self.now.get(r, (r, 0))

    def fresh(self, key):
        return self.known.setdefault(key, f"#{len(self.known)}")

    def place(self, m):
        base, index = self.of(arm64.regs(m.base)[0]) if m.base else ("", 0), self.of(arm64.regs(m.index)[0]) if arm64.regs(m.index) else None
        far = arm64.number(m.offset) if m.offset else 0
        shift = int((re.search(r"#(\d+)", m.extend) or [0, 0])[1])
        key = (base[0], index and index[0], m.extend, m.offset if far is None else "")
        return key, base[1] + (far or 0) + ((index[1] << shift) if index else 0)

    def step(self, op, turn, i):
        """After the instruction: what its results are now."""
        new = {}
        plain = op.args[1:] if len(op.args) > 1 else []
        by = arm64.number(op.args[2].lstrip("#")) if op.name in ("add", "sub") and len(op.args) == 3 else None
        for r in op.defs:
            if op.name in ("add", "sub") and by is not None and len(arm64.regs(op.args[1])) == 1:
                s, d = self.of(arm64.regs(op.args[1])[0])
                new[r] = (s, d + (by if op.name == "add" else -by))
            elif op.name == "mov" and len(op.args) == 2 and len(arm64.regs(op.args[1])) == 1 and "[" not in op.text:
                new[r] = self.of(arm64.regs(op.args[1])[0])
            elif op.mem:
                new[r] = (f"load {turn} {i} {r}", 0)
            else:
                new[r] = (self.fresh((op.name, r in ("flags",), tuple(self.of(x) for x in op.uses), tuple(a for a in plain if not arm64.regs(a)))), 0)
        if op.back:
            r, d = op.back
            s = self.of(r)
            new[r] = (s[0], s[1] + d) if d is not None else (f"moved {turn} {i}", 0)
        self.now.update(new)


def fused(op, before):
    """A compare and the branch on it go through as one."""
    return op.kind == "branch" and "flags" in op.uses and before is not None and before.name in ("cmp", "subs", "cmn", "tst", "adds", "ands")


def schedule(ops, m, turns, only_data=False, hand_over=True):
    """`hand_over` False: no load waits for a store. Every instruction of `turns` turns, in program order. `only_data`: as if there were units and width without end, which leaves the chains."""
    pipes = {k: [_Pipe() for _ in range(u["count"])] for k, u in m["units"].items()}
    ready, stores, values = {}, {}, _Values()             # register: (when, step)
    steps, slot, turn_slot, retire = [], 0, None, []
    last, last_step = 0.0, None
    for turn in range(turns):
        for i, op in enumerate(ops):
            k, front = len(steps), "width"
            one = fused(op, ops[i - 1] if i else None)
            if i == 0 and turn_slot is not None and ops[-1].kind == "branch" and slot < turn_slot + m["width"]:
                slot, front = turn_slot + m["width"], "taken branch"
            if len(retire) >= m["window"] and not only_data:
                free, by = retire[-m["window"]]
                if math.ceil(free - 1e-9) * m["width"] > slot:
                    slot, front = math.ceil(free - 1e-9) * m["width"], ("window", by)
            if i == 0:
                turn_slot = slot
            came = 0.0 if only_data else float(slot // m["width"])
            if not one:
                slot += 1
            t, why = came, None
            for r in op.uses:
                when, by = ready.get(r, (0.0, None))
                if r in op.addend and r not in op.defs[1:]:
                    when -= max(0.0, m["lat"][op.lat] - 1)
                if when > t + 1e-9:
                    t, why = when, {"kind": "operand", "reg": r, "step": by}
            hold = m["lat"][op.lat] + op.extra
            place = values.place(op.mem) if op.mem else None
            if op.kind == "load" and place and hand_over:
                for far, size, when, by in reversed(stores.get(place[0], ())):
                    if k - by > m["window"]:
                        break
                    if far < place[1] + op.mem.size and place[1] < far + size:
                        hold = m["lat"]["forward"]
                        if when > t + 1e-9:
                            t, why = when, {"kind": "store", "step": by}
                        else:
                            why = why or {"kind": "store", "step": by, "early": True}
                        break
            could, start, unit, holder = t, t, None, None
            if op.kind in pipes and not one and not only_data:
                held = m["units"][op.kind]["hold"]
                for s in range(op.slots):
                    at = [p.fit(t, held) for p in pipes[op.kind]]
                    n = min(range(len(at)), key=lambda x: at[x])
                    if s == 0:
                        start, unit = at[n], n
                        if start > t + 1e-9:
                            holder = next((b[2] for b in pipes[op.kind][n].busy if abs(b[1] - start) < 1e-6), None)
                    end_slot = at[n]
                    pipes[op.kind][n].take(at[n], held, k)
                end = end_slot + hold
            else:
                end = start + hold
            steps.append({"i": i, "turn": turn, "in": came, "could": could, "start": start, "end": end, "wait": why, "unit": unit, "holder": holder, "front": front})
            pointer = ready.get(op.back[0], (0.0, None)) if op.back else None
            values.step(op, turn, i)
            for r in op.defs:
                ready[r] = (end, k)
            if op.back:                                     # the pointer moves on without waiting for the data
                ready[op.back[0]] = (max(came, pointer[0]) + m["lat"]["int"], k)
                steps[-1]["pointer"] = (op.back[0], pointer[1])     # where its last place came from
            if op.mem and "w" in op.mem.does and place:
                stores.setdefault(place[0], []).append((place[1], op.mem.size, end, k))
                if len(stores[place[0]]) > 64:
                    del stores[place[0]][:32]
            if end > last:
                last, last_step = end, k
            retire.append((last, last_step))
            steps[-1]["out"] = last
    return steps


def settled(steps, count):
    """Cycles a turn once it has settled: over the later half."""
    turns = len(steps) // count
    half = turns // 2
    return (steps[-1]["out"] - steps[half * count - 1]["out"]) / (turns - half) if half else steps[-1]["out"] / turns


def walk(steps, ops, m):
    """Back from the last result to the middle turn, always to what held the instruction up. Every cycle on the way gets one cause."""
    k = max(range(len(steps) - len(ops), len(steps)), key=lambda x: steps[x]["end"])
    stop, node, spent, on = len(steps) // len(ops) // 2, "start", {}, []
    began = steps[k]["end"]
    spent[("result", steps[k]["i"])] = steps[k]["end"] - steps[k]["start"]

    def add(key, cycles):
        spent[key] = spent.get(key, 0) + cycles
    while steps[k]["turn"] >= stop:
        s = steps[k]
        if node == "start":
            on.append(k)
            if s["holder"] is not None:
                q = s["holder"]
                add(("unit", ops[s["i"]].kind), s["start"] - steps[q]["start"])
                k = q
            elif s["wait"] and s["wait"]["step"] is not None and not s["wait"].get("early"):
                q = s["wait"]["step"]
                if s["wait"].get("reg") and steps[q].get("pointer", ("",))[0] == s["wait"]["reg"]:
                    add(("result", steps[q]["i"]), s["start"] - steps[q]["in"])         # a moved pointer: ready as soon as it came in
                    k, node = q, "in"
                    continue
                add(("store" if s["wait"]["kind"] == "store" else "result", s["i"] if s["wait"]["kind"] == "store" else steps[q]["i"]), s["start"] - steps[q]["start"])
                k = q
            else:
                node = "in"
                add(("front end", None), s["start"] - s["in"])
        else:
            front = s["front"]
            if isinstance(front, tuple):
                q = front[1]
                add(("window", steps[q]["i"]), s["in"] - steps[q]["start"])
                k, node = q, "start"
            elif k == 0:
                break
            elif front == "taken branch":
                q = k - len(ops)
                add(("taken branch", None), s["in"] - steps[q]["in"])
                k = q
            else:
                add(("front end", None), s["in"] - steps[k - 1]["in"])
                k -= 1
    total = began - steps[k]["start" if node == "start" else "in"]
    return spent, total, on


def bounds(ops, m, chain):
    """The least a turn could take by each limit alone, the largest first."""
    use, n, before = {}, 0, None
    for op in ops:
        one = fused(op, before)
        n += not one
        if op.kind in m["units"] and not one:
            use[op.kind] = use.get(op.kind, 0) + op.slots
        before = op
    out = [{"id": "front end", "cycles": n / m["width"], "text": f"{n} instructions through a front end that takes {m['width']} a cycle", "kind": "measured"}]
    for k, c in use.items():
        u = m["units"][k]
        out.append({"id": k, "cycles": c * u["hold"] / u["count"], "use": c, "count": u["count"], "hold": u["hold"], "kind": u["kind"],
                    "text": f"{_plural(c, 'operation')} for {u['count']} {NAMES[k]}{'s' if u['count'] > 1 else ''}" + (f", each held {u['hold']:.4g} cycles" if u["hold"] != 1 else "")
                    + (f" ({u['rate']:.2f} a cycle measured)" if u["rate"] and u["hold"] == 1 and abs(u["rate"] - u["count"]) > 0.05 else "")})
    if ops[-1].kind == "branch":
        out.append({"id": "taken branch", "cycles": 1.0, "text": "one taken branch a cycle", "kind": "assumed"})
    out.append({"id": "chain", "cycles": chain, "text": "the longest chain from one turn to the next", "kind": "modelled"})
    return sorted(out, key=lambda b: -b["cycles"])


def _plural(n, word):
    return f"{round(n, 2):g} {word}{'' if abs(n - 1) < 1e-9 else 's'}"


def _limit(cycles, found, chain_rows, ops, names, spent):
    top = found[0]
    if cycles > top["cycles"] * 1.08 + 0.05:
        key = max(spent, key=spent.get, default=("mix", None))
        return {"id": "mix", "text": f"No single limit: the largest allows {_plural(top['cycles'], 'cycle')} ({top['text']}), and getting in each other's way makes it {round(cycles, 2):g}."
                + (f" Most of the walk back is {key[0]}." if key[0] != "mix" else "")}
    if top["id"] == "chain":
        runs = []                                           # four of the same in a row are said once
        for r in chain_rows:
            if runs and runs[-1][0] == names[r]:
                runs[-1][1] += 1
            else:
                runs.append([names[r], 1])
        who = ", ".join((f"{c} x " if c > 1 else "") + who for who, c in runs[:5]) + (f" and {len(runs) - 5} more" if len(runs) > 5 else "")
        return {"id": "chain", "text": f"Waiting for its own last turn: a chain through {who} takes {_plural(top['cycles'], 'cycle')} a turn, whatever else is free."}
    if top["id"] == "front end":
        return {"id": "front end", "text": f"Its own length: {top['text']}."}
    if top["id"] == "taken branch":
        return {"id": "taken branch", "text": "The jump back: a turn can't be shorter than one cycle. Unrolling would help."}
    return {"id": top["id"], "text": f"A full unit in each turn: {top['text']}."}


# Where a run here disagreed with the model, said on the view of a loop it matters to (docs/CPU_DEEP.md has the runs).
FORWARD = "A load here takes a value a store has just written. An M3 sometimes hands it over at once and sometimes makes the load wait, and what decides that isn't known. The range runs from no wait at all to the longest one measured. The schedule below is drawn with the wait."
SLOWEST = 6.97 / 6.25                 # the most a loop with such a wait was measured over its model
ATOMIC = "Locked operations are modelled too slow: a lone casal took 4.6 cycles where its cost here is 7, and one with a load of the same place took 9.0 where the model says 15.3. Measure this one."


def look(built, start, end, cpu=OWN, first=0, turns=3, syntax="intel"):
    """The view of one loop: rows, the steps of `turns` turns from `first`, the chain and the limits."""
    rows = built["rows"]
    if not 0 <= start <= end < len(rows):
        raise core.Refused("Choose a loop in the listing.")
    index = [i for i in range(start, end + 1) if "text" in rows[i]]
    if not index or len(index) > 400:
        raise core.Refused("The view takes a loop of 1 to 400 instructions.")
    if cpu != OWN:
        return _llvm(built, start, end, cpu, index, turns, syntax)
    if built["arch"] != "arm64":
        raise core.Refused("The measured costs are for this Mac's own core. Choose an x86 chip for an x86 build.")
    calls = [rows[i]["text"].replace("\t", " ") for i in index if re.fullmatch(r"blr?", rows[i]["op"])]
    if calls:
        raise core.Refused(f"This loop calls a function ({calls[0]}), and the model can't see inside a call.")
    c = costs()
    if not c:
        raise core.Refused(f"Nobody has measured the costs of {core.machine()['cpu']} yet. Choose a chip LLVM has a table for.")
    m, ops = machine(c), [arm64.decode(rows[i]["text"]) for i in index]
    many = max(24, min(3 * WINDOW // len(ops) + 8, 9000 // len(ops) + 4))
    first = min(first, many - 1)
    turns = min(turns, many - first)
    steps = schedule(ops, m, many)
    free = schedule(ops, m, min(many, 64), only_data=True)
    per_turn, chain = settled(steps, len(ops)), settled(free, len(ops))
    if chain < 0.02:
        chain = 0.0
    chained = sorted({free[k]["i"] for k in _chain(free, len(ops))}) if chain else []
    spent, total, _ = walk(steps, ops, m)
    names = {i: f"{op.name} (line {rows[index[i]]['line'] or '?'})" for i, op in enumerate(ops)}
    found = bounds(ops, m, chain)
    n, half = len(ops), many // 2
    shown = []
    for k in range(first * n, (first + turns) * n):
        s, op = steps[k], ops[steps[k]["i"]]
        waits = []
        if s["could"] > s["in"] + 1e-9:
            w = s["wait"]
            q = steps[w["step"]] if w["step"] is not None else None
            waits.append({"kind": w["kind"], "from": s["in"], "to": s["could"], "reg": w.get("reg"), "row": index[q["i"]] if q else None, "turn": q["turn"] if q else None,
                          "text": _says(w, q, s, ops)})
        if s["start"] > s["could"] + 1e-9:
            q = steps[s["holder"]] if s["holder"] is not None else None
            count = m["units"][op.kind]["count"]
            waits.append({"kind": "unit", "from": s["could"], "to": s["start"], "unit": op.kind, "row": index[q["i"]] if q else None, "turn": q["turn"] if q else None,
                          "text": (f"both {NAMES[op.kind]}s were busy" if count == 2 else f"all {count} {NAMES[op.kind]}s were busy" if count > 1 else f"the {NAMES[op.kind]} was busy")
                          + (f", last with {ops[q['i']].name} of turn {q['turn'] + 1}" if q else "")})
        if isinstance(s["front"], tuple):
            q = steps[s["front"][1]]
            waits.insert(0, {"kind": "window", "from": None, "to": s["in"], "row": index[q["i"]], "turn": q["turn"], "text": f"the window of {WINDOW} instructions was full until {ops[q['i']].name} of turn {q['turn'] + 1} finished"})
        shown.append({"row": index[s["i"]], "turn": s["turn"], "in": s["in"], "could": round(s["could"], 3), "start": round(s["start"], 3), "end": round(s["end"], 3), "out": round(s["out"], 3),
                      "unit": f"{op.kind} {s['unit'] + 1}" if s["unit"] is not None else None, "waits": waits})
    later = steps[half * n:]
    waits_for_store = any(s["wait"] and s["wait"]["kind"] == "store" for s in later)
    least = settled(schedule(ops, m, min(many, 64), hand_over=False), len(ops)) if waits_for_store else per_turn
    span = [round(least, 3), round(per_turn * SLOWEST, 3)] if waits_for_store and least < per_turn * 0.95 else None
    info = []
    for i, op in enumerate(ops):
        mine = later[i::n]
        info.append({"row": index[i], "line": rows[index[i]]["line"], "text": rows[index[i]]["text"], "unit": op.kind if op.kind in m["units"] else None, "unit_name": NAMES.get(op.kind),
                     "latency": round(m["lat"][op.lat] + op.extra, 2), "latency_kind": "measured" if not op.extra else "assumed", "from_store": any(s["wait"] and s["wait"]["kind"] == "store" for s in mine),
                     "waits_for_data": round(sum(s["could"] - s["in"] for s in mine) / len(mine), 2), "waits_for_unit": round(sum(s["start"] - s["could"] for s in mine) / len(mine), 2),
                     "chain": i in chained})
        if info[-1]["from_store"]:
            info[-1]["latency"] = round(m["lat"]["forward"], 2)
    turns_walked = max(1e-9, total / per_turn) if per_turn else 1
    held = sorted(({"kind": k, "row": index[i] if isinstance(i, int) else None, "unit": i if isinstance(i, str) else None, "cycles": round(v / turns_walked, 3)} for (k, i), v in spent.items() if v / turns_walked > 0.005),
                  key=lambda x: -x["cycles"])
    return {"kind": "modelled", "cpu": {"id": OWN, "label": f"{c['chip']}, measured costs"}, "start": start, "end": end, "first": first, "turns": turns,
            "cycles": round(per_turn, 3), "range": span, "ipc": round(n / per_turn, 2) if per_turn else None, "instructions": n,
            "limit": _limit(per_turn, found, chained, ops, names, spent), "bounds": [{**b, "cycles": round(b["cycles"], 3)} for b in found],
            "chain": {"cycles": round(chain, 3), "rows": [index[i] for i in chained]}, "held": held, "rows": info, "steps": shown,
            "units": {k: {**u, "name": NAMES[k]} for k, u in m["units"].items()}, "width": m["width"],
            "sources": {"schedule": {"kind": "modelled", "source": "cpu/cycles.py: an out-of-order core with the costs below. Nothing watched the real one."},
                        "costs": {"kind": "measured", "source": f"{c['file']}, by calibrate.c on {c['chip']}"},
                        "assumed": {"kind": "assumed", "source": "; ".join(f"{v} {w}" for v, w in ASSUMED.values()) + ". One taken branch a cycle. Shifted and converted operands cost the profiler's own guesses."}},
            "note": "Every load hits the first cache and every branch is predicted. A load waits for an earlier store only when their addresses are written so that they must be the same place.",
            "doubts": [text for on, text in ((span, FORWARD), (any(op.kind == "atomic" for op in ops), ATOMIC)) if on]}


def through(cpu):
    """(chip, core) when that chip's pipeline is known in full (core/chips/) and ARM code can be followed through it, else None. `cpu`: a chip, chip:core, or None for this Mac."""
    import pipe
    name, _, which = (cpu or "").partition(":")
    if name == OWN:
        return None
    all_, same = pipe.chips(), pipe._module("chips").same
    c = next((x for x in all_ if x["programs"] and (x["id"] == name if name else same(x["id"]) == same(core.machine()["cpu"]))), None)
    if c and which and which not in [x["id"] for x in c["cores"]]:
        raise core.Refused(f"{c['name']} has these cores: {', '.join(str(x['id']) for x in c['cores'])}.")
    return (c["id"], which or c["cores"][0]["id"]) if c else None


def view(built, start, end, cpu=None, first=0, turns=3, syntax="intel"):
    """The loop on the best model there is for a chip: its pipeline part by part where core/chips/ has it, else `look`. The same shape from both; "model" says which it was."""
    at = through(cpu) if built["arch"] == "arm64" else None
    if not at:
        got = look(built, start, end, cpu or OWN, first, turns, syntax)
        return {**got, "states": None, "unchecked": None, "model": "cpu/cycles.py, this Mac's measured costs in a simple out-of-order core" if got["cpu"]["id"] == OWN else "llvm-mca, with LLVM's table for this chip"}
    import pipe
    g = pipe.look(built, start, end, *at, first, turns)
    n, work = g["instructions"], g["work"]
    steps = []
    for s in g["life"]:
        if s["how"] != "run":                               # no unit of its own: it waits for nothing on the way
            s = {**s, "issued": s["done"], "ready": s["done"]}
        steps.append({"row": s["row"], "turn": s["turn"], "in": s["renamed"], "could": s["ready"] if s["ready"] is not None else s["renamed"], "start": s["issued"] if s["issued"] is not None else s["renamed"],
                      "end": s["done"], "out": s["retired"], "unit": s["unit"], "how": s["how"], "waits": [{"kind": w["kind"], "row": w.get("row"), "turn": w.get("turn"), "cycles": w["cycles"], "text": w["text"]} for w in s["waits"] if w["kind"] != "order"]})
    chain = set(g["chain"]["rows"])
    rows = [{"row": r["row"], "line": r["line"], "text": r["text"], "unit": ", ".join(sorted(r["units"])) or None, "unit_name": work.get(r["class"]), "how": r["how"], "waits_for_data": r["wait_result"], "waits_for_unit": r["wait_unit"],
             "waits_for_place": r["wait_place"], "chain": r["row"] in chain} for r in g["rows"]]
    chip = next(c for c in pipe.chips() if c["id"] == at[0])
    return {"kind": "modelled", "model": f"core/model.py, with core/chips/{at[0]}.json: each part of the core and its size", "cpu": {"id": ":".join(at), "label": f"{chip['name']}, {next(c['name'] for c in chip['cores'] if c['id'] == at[1]).lower()}"},
            "start": start, "end": end, "first": g["from"], "turns": turns, "cycles": g["cycles"], "range": None, "states": g["states"], "holds": g["holds"], "unchecked": g["unchecked"], "ipc": g["ipc"], "instructions": n,
            "limit": {"id": g["least"][0]["id"] if g["least"] else None, "text": g["headline"]}, "bounds": [{"id": x["id"], "cycles": round(x["cycles"], 3), "text": x["text"], "kind": "modelled"} for x in g["least"]],
            "chain": g["chain"], "held": [{"kind": b["cause"], "row": b["row"], "unit": None, "cycles": round(b["slots"] / g["slot_total"] * g["cycles"], 3), "text": b["text"]} for b in g["because"]],
            "rows": rows, "steps": steps, "units": {}, "width": g["width"], "sources": g["sources"], "note": g["note"], "doubts": g["doubts"]}


def beside(args, built, start, end, got):
    """`compare` for whichever model `got` came from."""
    if ":" not in got["cpu"]["id"]:
        return compare(args, built, start, end, got)
    if got["unchecked"]:
        return {"error": got["unchecked"]}
    import pipe
    return pipe.compare(args, built, start, end, {k: got[k] for k in ("cycles", "states", "holds", "instructions")})


def _chain(free, n):
    """The instructions of the chain that crosses turns: back from the last result, through what each waited for."""
    k, seen = max(range(len(free) - n, len(free)), key=lambda x: free[x]["end"]), []
    pointer = None                                          # the register, while the walk is on a pointer that loads or stores move
    while k is not None and free[k]["turn"] > 1:
        seen.append(k)
        if pointer:
            k = free[k]["pointer"][1]
        else:
            w = free[k]["wait"]
            k, reg = (w["step"], w.get("reg")) if w else (None, None)
            pointer = reg if k is not None and reg else None
        if k is None or not pointer or free[k].get("pointer", ("",))[0] != pointer:
            pointer = None
    late = len(free) // n - 2                               # the end of the walk may leave the chain: only what comes back every turn is in it
    count = {}
    for k in seen:
        count[free[k]["i"]] = count.get(free[k]["i"], 0) + 1
    return [k for k in seen if count[free[k]["i"]] >= max(2, 0.3 * late)] if seen else []


def _says(w, q, s, ops):
    if q is None:
        return "a value from before the loop"
    whose = "this turn" if q["turn"] == s["turn"] else "the turn before" if q["turn"] == s["turn"] - 1 else f"{s['turn'] - q['turn']} turns before"
    what = ops[q["i"]].name
    return f"the value {what} stores to the same place, {whose}" if w["kind"] == "store" else f"{'the flags' if w['reg'] == 'flags' else w['reg']} from {what}, {whose}"


# ---------------------------------------------------------------- other chips: llvm-mca

def _x86(word):
    """One name for a register however wide: ymm3 and xmm3, or rax, eax and al."""
    if word[1:3] == "mm":
        return "v" + word[3:]
    if re.match(r"r\d", word):
        return re.sub(r"[dwb]$", "", word)
    bare = word.lstrip("re") if len(word) == 3 else word
    return bare[0] + "x" if bare[0] in "abcd" and bare[-1] in "xlh" and len(bare) == 2 and bare != "bp" else bare


def _riscv(text):
    """What a RISC-V instruction reads and writes. The first register is the result, but for stores and branches. A group of vector registers goes by its first."""
    name, _, rest = text.partition("\t")
    regs = re.findall(r"\b(?:x\d+|[ast]\d+|f[ast]?\d+|ra|sp|gp|tp|v\d+)\b", rest)
    reads = {r: r for r in regs}
    if re.match(r"(s[bhwd]|fs[hwd]|b(eq|ne|lt|ge|gt|le)[uz]?|jr?|ret)$|vs(\w*seg\d|s?e\d|[ou]xei|[1248]r|m\.)", name):
        return {**reads, **({"vl": "the vector length"} if name[0] == "v" else {})}, set()
    first = regs[:1]
    if not re.match(r"vf?w?n?m(acc|add|sac|sub)", name):
        reads = {r: r for r in regs[1:]}
    if name.startswith("vset"):
        return reads, {*first, "vl"}
    return {**reads, **({"vl": "the vector length"} if name[0] == "v" else {})}, set(first)


def _reads_writes(text, arch, syntax):
    """Registers an instruction reads, each with its name as written, and those it writes: enough to say what it waited for.
    For x86 they come from the words, not from a table."""
    if arch == "riscv64":
        return _riscv(text)
    if arch == "arm64":
        op = arm64.decode(text)
        return {r: r for r in op.uses}, set(op.defs) | ({op.back[0]} if op.back else set())
    name, _, rest = text.partition("\t")
    args = arm64.split(rest.replace("(", "[").replace(")", "]"))
    if syntax == "att":
        args.reverse()

    def names(t):
        return {_x86(w): w for w in re.findall(r"\b([xyz]mm\d+|r[abcd]x|e?[abcd]x|[re]?(?:[sd]i|[sb]p)|[abcd][lh]|r\d+[dwb]?)\b", t)}
    first, others = names(args[0]) if args else {}, {k: v for a in args[1:] for k, v in names(a).items()}
    memory, flags = bool(args) and "[" in args[0], {"flags": "flags"}
    if name.startswith("j"):
        return (flags if name != "jmp" else {}), set()
    if re.match(r"v?(cmp[bwlq]?$|test|ucomis|comis)", name):
        return {**first, **others}, {"flags"}
    if name.startswith(("set", "cmov", "adc", "sbb")):
        others.update(flags)
    writes = set() if memory else set(first)
    if re.match(r"(add|sub|inc|dec|neg|and|or|xor|shl|shr|sar|sal|imul|adc|sbb)", name) and not re.search(r"[ps][sd]$", name):
        writes.add("flags")
    if re.match(r"v?p?xor", name) and len(set(args[-2:])) == 1:
        return {}, writes                                   # a register with itself: zero, and nothing is waited for
    only_writes = re.match(r"v?mov|lea|v?p?broadcast|v?cvt|set", name) or name.startswith("v") and not re.match(r"vfn?m(add|sub)|vpdp|vpternlog", name)
    return (others if only_writes and not memory else {**first, **others}), writes


def _llvm(built, start, end, cpu, index, turns, syntax):
    """llvm-mca's own timeline in the same shape. It says when; which operand or unit is worked out here from the times and the registers."""
    m = core.model(built["rows"], start, end, built["arch"], cpu, syntax)
    rows, info = built["rows"], {r["row"]: r for r in m["rows"]}
    ports = {p["index"]: p["name"] for p in m["ports"]}
    steps, last, shown = [t for t in m["timeline"] if t["iteration"] < turns], {}, []
    base = min((t["dispatched"] for t in steps), default=0)
    for k, t in enumerate(steps):
        text = rows[t["row"]]["text"]
        reads, writes = _reads_writes(text, built["arch"], syntax)
        came, begun = t["dispatched"] - base, t["issued"] - base
        could = max(t["ready"] - base, min(begun, came + 1))        # going from the front end to a unit takes llvm-mca one cycle
        waits = []
        if t["ready"] > t["dispatched"]:
            by = max((last[r] for r in reads if r in last), key=lambda q: steps[q]["executed"], default=None)
            q = steps[by] if by is not None and steps[by]["executed"] - base >= could - 1 else None         # some operands are read late, so it may start before that result is out
            reg = next((reads[r] for r in reads if last.get(r) == by), None) if q else None
            whose = "" if not q else "this turn" if q["iteration"] == t["iteration"] else "the turn before" if q["iteration"] == t["iteration"] - 1 else f"{t['iteration'] - q['iteration']} turns before"
            waits.append({"kind": "operand", "from": came, "to": could, "reg": reg, "row": q["row"] if q else None, "turn": q["iteration"] if q else None,
                          "text": f"{'the flags' if reg == 'flags' else reg} from {rows[q['row']]['op']}, {whose}" if q else "an earlier result. llvm-mca doesn't say which"})
        if begun > could:
            mine = [ports[p] for p in info[t["row"]]["ports"] if p in ports]
            waits.append({"kind": "unit", "from": could, "to": begun, "unit": ", ".join(mine), "row": None, "turn": None, "text": f"a unit was busy ({', '.join(mine[:4]) or 'llvm-mca does not say which'})"})
        for r in writes:
            last[r] = k
        shown.append({"row": t["row"], "turn": t["iteration"], "in": came, "could": could, "start": begun, "end": max(t["executed"], t["issued"]) - base, "out": t["retired"] - base, "unit": None, "waits": waits})
    front = m["uops"] / m["width"]
    found = [{"id": "front end", "cycles": round(front, 3), "text": f"{m['uops']:g} micro-ops through a front end that takes {m['width']} a cycle", "kind": "modelled"}]
    found += [{"id": p["name"], "cycles": p["use"], "text": f"port {p['name']}", "kind": "modelled"} for p in m["ports"]]
    chained = set()                                         # what the last turn's latest result waited for, as far back as the timeline goes
    k = max(range(len(shown)), key=lambda x: shown[x]["end"], default=None)
    at = {(s["row"], s["turn"]): i for i, s in enumerate(shown)}
    while k is not None and k not in chained:
        chained.add(k)
        w = next((w for w in shown[k]["waits"] if w["kind"] == "operand" and w["row"] is not None), None)
        k = at.get((w["row"], w["turn"])) if w else None
    n = len(index)
    crosses = sorted({shown[k]["row"] for k in chained if sum(shown[j]["row"] == shown[k]["row"] for j in chained) > 1})
    return {"kind": "modelled", "cpu": m["cpu"], "start": start, "end": end, "first": 0, "turns": len({s["turn"] for s in shown}), "cycles": m["cycles"], "ipc": m["ipc"], "instructions": n,
            "limit": {"id": m["limit"]["kind"], "text": m["limit"]["text"]}, "bounds": sorted(found, key=lambda b: -b["cycles"])[:12], "chain": {"cycles": None, "rows": crosses}, "held": [],
            "rows": [{"row": i, "line": rows[i]["line"], "text": rows[i]["text"], "unit": ", ".join(ports[p] for p in info[i]["ports"] if p in ports) or None, "unit_name": None, "latency": info[i]["latency"], "latency_kind": "modelled",
                      "chain": i in crosses} for i in index if i in info],
            "steps": shown, "units": {}, "width": m["width"],
            "sources": {"schedule": {"kind": "modelled", "source": f"llvm-mca with LLVM's {m['cpu']['table']} table. Nothing ran."}},
            "note": " ".join(filter(None, [m["cpu"].get("warn"), "Every load hits the first cache and every branch is predicted. llvm-mca gives the first three turns only, and no reason for a wait: which result it was is worked out here from the registers and the times.",
                                          "" if any(s["waits"] for s in shown) else "No wait is drawn, as in a core that starts instructions in order: there each one waits before it comes in, and llvm-mca doesn't say for what.", m["note"]]))}


# ---------------------------------------------------------------- beside a real run

def compare(args, built, start, end, got):
    """The whole call measured on this Mac, over the number of turns this loop took in it (counted)."""
    import memory
    if not core.on_this_mac(args["target"]):
        return {"error": "This build can't be measured here."}
    traced = memory.trace(**args, count=1)
    turns = next((x["turns"] for x in traced["loops"] if x["start"] == start), 0)
    if not turns:
        return {"error": "This loop didn't run at this size."}
    run = core.run(**args)
    each = run["cycles"] / turns
    return {"kind": "measured", "cycles": round(each, 3), "turns": turns, "n": run["n"], "call": round(run["cycles"], 1), "spread": run["spread"], "notes": run["notes"],
            "ratio": round(each / got["cycles"], 3) if got["cycles"] else None,
            "text": f"{run['cycles']:,.0f} cycles a call, over the {turns:,} turns this loop took. Everything outside the loop is in it too, so it is at most a little high for a long loop and means little for a short one."
                    + (" It is under the model's: calls follow each other here, and this core can start the next one before this one's chain has ended." if each < 0.9 * got["cycles"] else "")}
