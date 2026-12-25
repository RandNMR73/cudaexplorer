"""Which unit each SASS instruction uses, what it waits for, and where the schedulers' cycles go. Used by look.py.

Everything here is worked out from the machine code: the scheduling the compiler wrote into each instruction, and times from chips/l4.json. Nothing is run.
"""
from __future__ import annotations

import json
import re
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CHIP = ROOT / "chips" / "l4.json"
PIPES = ROOT / "sass-isa" / "schemas" / "sm_89" / "pipes.json"
FLOORS = ROOT / "measured" / "tools" / "smmodel" / "data" / "pipe_floors_sm_89.json"
LAW = ROOT / "sass-isa" / "timing" / "law.json"
NAMES = {"pipe_alu": ["alu"], "pipe_fma": ["fma_heavy", "fma_lite"], "pipe_fmaheavy": ["fma_heavy"], "pipe_xu": ["xu"], "pipe_fp64": ["fp64"], "pipe_lsu": ["lsu"],
         "pipe_adu": ["adu"], "pipe_uniform": ["uniform"], "pipe_cbu": ["cbu"], "pipe_control": ["cbu"], "pipe_tensor": ["tensor"], "pipe_tex": ["tex"]}
SHARED = ("fp64", "lsu", "adu", "tex")         # one for the whole SM; the others are in each of its four partitions
PARTITIONS, SLOTS = 4, 12
ANSWERS = {"l1": "l1", "l2": "l2", "memory": "dram"}
SPAN = re.compile(r"\[0x([0-9a-f]+)\]\s*\{([^}]*)\}\s*(.+?)\s*;")
LEAVES = {"BRA", "BRX", "JMP", "JMX", "BRK", "BREAK", "CALL", "RET", "EXIT", "SYNC", "BSYNC", "KILL"}
SILENT = LEAVES | {"BAR", "BSSY", "BMOV", "NOP", "WARPSYNC", "YIELD", "MEMBAR", "CCTL", "DEPBAR"}
MOST = 400_000                  # instructions one model run plays


def from_word(word) -> list:
    """[stall, yields, write barrier, read barrier, barriers waited for, operands kept] of a 128-bit instruction."""
    w = int(word, 16) if isinstance(word, str) else word
    at = lambda low, bits: w >> low & (1 << bits) - 1  # noqa: E731
    name = lambda n: None if n == 7 else n  # noqa: E731
    return [at(105, 4), not at(109, 1), name(at(110, 3)), name(at(113, 3)), [i for i in range(6) if at(116 + i, 1)], at(122, 4)]


def from_spans(text) -> dict:
    """The same by row, from KernelScope's text of a function (studio/kernelscope/docs/SASS_EDIT.md, "Control spans"). It doesn't tell the operands kept: None."""
    out = {}
    for m in SPAN.finditer(text):
        c = [1, False, None, None, [], None]
        for t in m[2].replace("!", "").split():
            if t == "Y":
                c[1] = True
            elif t[0] == "S":
                c[0] = int(t[1:])
            elif t[0] in "WR" and t[1:] != "-":
                c[2 if t[0] == "W" else 3] = int(t[1:])
            elif t[0] == "B" and t[1:] != "-":
                c[4] = [int(x) for x in t[1:].split(",")]
        out[str(int(m[1], 16) // 16)] = c
    return out


def for_listing(text, rows) -> dict:
    """from_spans for the rows of a listing, or {} when the text is of something else. The text goes on after the listing, with a jump to itself and padding."""
    control, said = from_spans(text), {str(int(m[1], 16) // 16): m[3] for m in SPAN.finditer(text)}
    if not rows or any(str(k) not in said or opcode(said[str(k)]) != opcode(v[1]) for k, v in rows.items()):
        return {}
    return {str(k): control[str(k)] for k in rows}


class Chip:
    def __init__(self, path=CHIP):
        d = json.loads(Path(path).read_text(encoding="utf-8"))
        self.parts, self.work = {p["id"]: p for p in d["pipeline"]}, {w["id"]: w for w in d["work"]}
        self.memory = {m["id"]: m for m in d["memory"]}
        self.pipes = json.loads(PIPES.read_text(encoding="utf-8"))
        self.floors = json.loads(FLOORS.read_text(encoding="utf-8"))["floors"]
        self.release = json.loads(LAW.read_text(encoding="utf-8"))["archs"]["sm_89"]["release"]["values"]



def opcode(sass) -> str:
    return re.sub(r"^@!?U?P\w+\s+", "", sass.strip()).split(None, 1)[0].rstrip(";")


def longest(name, table):
    """The entry for an instruction with the most of its modifiers, or None."""
    parts = name.split(".")
    return next((table[".".join(parts[:n])] for n in range(len(parts), 0, -1) if ".".join(parts[:n]) in table), None)


def floor(chip, op):
    """Cycles its unit is taken, from the timed instructions: this one, or those most like it when they agree. None otherwise."""
    if op in chip.floors:
        return chip.floors[op]["floor_cyop"]
    base, *mods = op.split(".")
    like = {}
    for name, got in chip.floors.items():
        b, *m = name.split(".")
        if b == base:
            like.setdefault(len(set(m) & set(mods)), set()).add(got["floor_cyop"])
    return next(iter(like[max(like)])) if like and len(like[max(like)]) == 1 else None


def unit(chip, sass) -> dict:
    """{can, busy, busy_from, sure}: units that can take it, and how many cycles one is taken for a warp."""
    op = opcode(sass)
    row = longest(op, chip.pipes) or {}
    can = NAMES.get(row.get("pipe"), [])
    if op.startswith("NOP"):
        can = []
    if can == ["cbu"] and op.startswith("U"):
        can = ["uniform"]                            # the table files a few uniform moves under control
    sure = (row.get("pipe_provenance") or {}).get("basis") == "measured"
    timed, usual = floor(chip, op), (chip.parts[can[0]].get("rate") or {}).get("value") if can else None
    if timed and can and can[0] not in ("lsu", "adu"):
        busy, where = timed * len(can), "measured"
    elif usual:
        busy, where = 1 / usual, "measured" if sure else "assumed"
    else:
        busy, where = None, "unknown"
    return {"can": can, "busy": busy, "busy_from": where, "sure": sure}


def latency(chip, sass, answered="l1"):
    """(cycles until its barrier clears, or None when nobody knows, where the number is from)."""
    op = opcode(sass)
    base = op.split(".")[0]
    if base in ("LDG", "LD") and answered != "l1":
        return chip.memory[ANSWERS[answered]]["latency"]["value"], "measured"
    got = longest(op, chip.release) or {}
    if got.get("value") is None:
        got = chip.release.get(base) or {}
    return got.get("value"), got.get("status", "unknown")


def sources(sass) -> list:
    """The registers a plain instruction reads, for the banks: only forms whose operands are all single registers. None for the rest."""
    op, _, rest = re.sub(r"^@!?U?P\w+\s+", "", sass.strip()).partition(" ")
    if op.split(".")[0] not in ("FFMA", "FADD", "FMUL", "IMAD", "IADD3", "LOP3", "SHF", "LEA") or ".WIDE" in op or ".64" in op or ".HI" in op:
        return None
    ops = [x.strip() for x in rest.rstrip("; ").split(",")]
    while ops[1:] and re.fullmatch(r"U?P\w+", ops[1]):
        ops.pop(1)                                  # carries it writes
    return sorted({int(m[1]) for x in ops[1:] for m in [re.fullmatch(r"[-~|]*R(\d+)(?:\.\w+)*\|?", x)] if m})


def setters(order, control, at, barrier):
    """Rows whose results a wait at `at` is for: back through the listing to the last wait on the same barrier; from the end when none is above, as in a loop."""
    n, out, turned = len(order), [], False
    for back in range(1, n + 1):
        k = at - back
        if k < 0 and out:
            break
        c = control.get(order[k % n])
        if not c:
            continue
        if barrier in (c[2], c[3]):
            out.append((order[k % n], "result" if c[2] == barrier else "registers read", k < 0))
        if barrier in c[4] and out:
            break
    return out


def table(run, chip=None) -> dict:
    """Every instruction in the listing: its unit, its scheduling, and whose result it waits for."""
    chip = chip or Chip()
    rows, control = run["rows"], run.get("control") or {}
    order, out = sorted(rows, key=int), []
    ends = next((i for i in range(len(order) - 1, -1, -1) if opcode(rows[order[i]][1]) not in ("NOP", "BRA")), len(order) - 1) + 1
    order = order[:ends]                                             # a loop to itself and padding follow the last real instruction
    for i, r in enumerate(order):
        line, sass = rows[r]
        c = control.get(r)
        got = {"row": int(r), "line": line, "sass": sass, **unit(chip, sass), "control": None, "waits": [], "bank": None}
        if c:
            got["control"] = dict(zip(("stall", "yields", "sets", "sets_read", "for", "keeps"), c))
            for b in c[4]:
                by = setters(order, control, i, b)
                got["waits"].append({"barrier": b, "on": [{"row": int(x), "sass": rows[x][1], "until": why, "from_the_turn_before": turn} for x, why, turn in by]})
        reads = sources(sass)
        if reads and not (c and c[5]):
            most = max(sum(1 for x in reads if x % 2 == k) for k in (0, 1))
            got["bank"] = {"registers": reads, "most_in_one": most, "extra": max(0, most - 2)}
        out.append(got)
    return {"source": "read from the machine code", "function": run.get("function"), "scheduling": bool(control), "rows": out,
            "notes": ["Which unit an instruction goes to was measured on an L4 for many of them. The rest, with sure false, are taken from a Blackwell card."]
            + ([] if control else ["This file has no scheduling in it, so what an instruction waits for can't be told. A new `take` saves it."]),
            "units": dict(Counter(" or ".join(g["can"]) or "none" for g in out).most_common())}


def unseen(rows, listed, i, then) -> list:
    """Rows run between listed[i] and the next traced one that a trace has no record of, because they write no register and touch no memory: branches, barriers, exits."""
    out = []
    for r in listed[i + 1:]:
        sass = rows[r][1]
        if r == then:
            return out
        op = opcode(sass)
        if not (sass.lstrip().startswith("@") or op.split(".")[0] in SILENT):
            break
        out.append(r)
        if op.split(".")[0] in LEAVES and not sass.lstrip().startswith("@"):
            break
    last = max((i for i, r in enumerate(out) if opcode(rows[r][1]).split(".")[0] in LEAVES), default=-1)
    return out[:last + 1]                                            # it went elsewhere, so the last branch on the way took it


def path(run, warp=None):
    """The rows a warp ran. A traced warp's own, as far as they were kept; else the listing once, from the top to the first unguarded EXIT."""
    if warp and warp.get("steps"):
        ran, listed = [str(s[0]) for s in warp["steps"]], sorted(run["rows"], key=int)
        at, out = {r: i for i, r in enumerate(listed)}, []
        for r, then in zip(ran, [*ran[1:], None]):
            out.append(r)
            if r in at and (then or not warp.get("lost")):
                out += unseen(run["rows"], listed, at[r], then)
        return out, bool(warp.get("lost"))
    out = []
    for r in sorted(run["rows"], key=int):
        out.append(r)
        if opcode(run["rows"][r][1]).startswith("EXIT") and not run["rows"][r][1].lstrip().startswith("@"):
            break
    return out, False


def slots(run, warps=None, answered="l1", chip=None) -> dict:
    """Plays warps through the SM's four partitions, a cycle at a time. Each cycle of each partition is an instruction, or lost to one named cause. Modelled."""
    if not run.get("control"):
        raise ValueError("this file has no scheduling in it, so what an instruction waits for can't be told; take it again")
    chip = chip or Chip()
    control, info, left = run["control"], {}, Counter()
    for r, (_, sass) in run["rows"].items():
        u, (late, _) = unit(chip, sass), latency(chip, sass, answered)
        info[r] = (u["can"], u["busy"] or 0, late, opcode(sass), control.get(r) or [1, False, None, None, [], 0])
    traced = run.get("trace") or []
    fit = SLOTS * PARTITIONS
    if warps is None:
        warps = min(fit, max(1, len(traced) or (run.get("warps_a_block") or 1)))
    if not 1 <= warps <= fit:
        raise ValueError(f"1 to {fit} warps are alive at once on an SM")
    group = max(1, min(run.get("warps_a_block") or 1, warps))
    crew, cut = [], False
    for i in range(warps):
        rows, short = path(run, traced[i % len(traced)] if traced else None)
        cut |= short
        crew.append({"id": i, "rows": rows, "at": 0, "ready": 0, "why": "count", "flags": {}, "block": i // group, "barrier": False, "life": []})
    if sum(len(w["rows"]) for w in crew) > MOST:
        raise ValueError(f"that is more than {MOST:,} instructions; give fewer --warps")
    ran = {r for w in crew for r in w["rows"]}
    for r in ran:
        can = info[r][0]
        if can and not info[r][1]:
            left.update([f"how long the {chip.parts[can[0]]['name'].lower()} is busy"])
    free, last, used, lost, t = {}, [None] * PARTITIONS, 0, Counter(), 0
    blame, busy = Counter(), Counter()

    def blocked(w, part):
        """(the first cycle it could go, why it can't now, the row behind that)"""
        r = w["rows"][w["at"]]
        can, _, _, op, c = info[r]
        best = (w["ready"], "count", w["rows"][w["at"] - 1] if w["at"] else r)
        if w["barrier"]:
            return (float("inf"), "sync", w["rows"][w["at"] - 1])
        for b in c[4]:
            until, by = w["flags"].get(b, (0, None))
            if until > best[0]:
                best = (until, "result", by)
        if can:
            until = min(free.get((u, None if u in SHARED else part), 0) for u in can)
            if until > best[0]:
                best = (until, "unit:" + can[0], r)
        return best
    alive = warps
    while alive:
        soonest = float("inf")
        turn = []
        for part in range(PARTITIONS):
            mine = [w for w in crew[part::PARTITIONS] if w["at"] < len(w["rows"])]
            if not mine:
                turn.append(("empty", None, float("inf")))
                continue
            state = {w["id"]: blocked(w, part) for w in mine}
            go = [w for w in mine if state[w["id"]][0] <= t]
            if not go:
                first = min(mine, key=lambda w: (state[w["id"]][0], w["id"]))
                turn.append((state[first["id"]][1], state[first["id"]][2], state[first["id"]][0]))
                continue
            w = next((x for x in go if x["id"] == last[part]), go[0])
            last[part] = w["id"]
            r = w["rows"][w["at"]]
            can, hold, late, op, c = info[r]
            if can:
                key = min(((u, None if u in SHARED else part) for u in can), key=lambda k: free.get(k, 0))
                free[key] = t + hold
                busy[can[0] if len(can) == 1 else key[0]] += hold
            for b, reading in ((c[2], False), (c[3], True)):
                if b is not None:
                    if late is None and not reading:
                        left.update([f"how long {op.split('.')[0]} takes to answer"])
                    until = t + (hold if reading else max(late or 0, hold))           # registers are taken to be read when the unit has started the warp
                    w["flags"][b] = max(w["flags"].get(b, (0, None)), (until, r), key=lambda x: x[0])
            w["life"].append((t, r))
            w["at"] += 1
            w["ready"] = t + max(1, c[0], 2 if c[1] else 1)
            used += 1
            turn.append(("used", r, t + 1))
            if op.startswith(("BAR.SYNC", "BARRIER.SYNC")):
                w["barrier"] = True
            team = [x for x in crew if x["block"] == w["block"] and x["at"] < len(x["rows"])]
            if team and all(x["barrier"] for x in team):             # a barrier opens when every warp of the block that still runs is at it
                for x in team:
                    x["barrier"], x["ready"] = False, max(x["ready"], t + 1)
        alive = sum(w["at"] < len(w["rows"]) for w in crew)
        soonest = min(x[2] for x in turn)
        if any(x[0] == "used" for x in turn) or not alive:
            step = 1
        else:                                                        # nothing changes until the first of them can go
            if soonest == float("inf"):
                raise ValueError("every warp waits at a barrier that never opens: the traced warps are not a whole block")
            step = max(1, int(-(-soonest // 1)) - t)
        for why, r, _ in turn:
            if why != "used":
                lost[why] += step
                if r is not None:
                    blame[why, r] += step
        t += step
    total = t * PARTITIONS
    assert used + sum(lost.values()) == total
    first = crew[0]["life"]
    rows = run["rows"]
    life = [{"row": int(r), "line": rows[r][0], "sass": rows[r][1], "issued": at, "waited": at - (first[i - 1][0] if i else 0)} for i, (at, r) in enumerate(first)]
    if any(info[r][4][0] == 0 for r in ran):
        left.update(["a stall count of 0"])
    notes = ["Modelled, one launch's warps and nothing else on the SM. The scheduler's choice between ready warps is a guess: it keeps on with one, then takes the oldest."]
    notes += [f"Every load of device memory is taken to be answered by {dict(l1='L1', l2='L2', memory='device memory')[answered]}."]
    notes += [] if traced else ["No warp was traced, so each instruction is played once, from the top to the first EXIT without a condition: no loop turns, no branch taken."]
    notes += ["Only part of what the warps ran was kept, so this is the beginning of them."] if cut else []
    return {"source": "modelled", "cycles": t, "warps": warps, "warps_a_block": group, "answered": answered, "traced": bool(traced), "cut": cut,
            "slots": {"all": total, "used": used, **dict(lost.most_common())},
            "worst": [{"cause": why, "row": int(r), "line": rows[r][0], "sass": rows[r][1], "slots": n} for (why, r), n in blame.most_common(12)],
            "units": {u: {"busy_cycles": round(n), "share": round(n / (t * (1 if u in SHARED else PARTITIONS)), 4)} for u, n in busy.most_common()},
            "life": life, "notes": notes, "left_out": sorted(left) + ["misses of the instruction caches", "register bank conflicts", "how full the queue to memory is"]}
