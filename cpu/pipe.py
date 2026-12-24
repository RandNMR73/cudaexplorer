"""Inside the core: a chip's pipeline (core/chips), and one loop of a program through it (core/model.py), with every slot of every cycle accounted for.

The pipeline is what somebody measured or published. What a program does in it is MODELLED: this Mac shows its counters only to an administrator. `compare` puts the measured
time beside it, and the cycles the model can't explain are shown as that and not spread over the rest.
"""
from __future__ import annotations

import importlib.util
import re
import sys
from pathlib import Path

import arm64
import core
import cycles
import deep

ROOT = Path(__file__).resolve().parents[1]
MOST = 10_000                           # instructions modelled: under a second for most loops


def _module(name):
    """core/NAME.py, under a name of its own: `core` is this folder's module, and `model` and `chips` are common words."""
    full = f"pipe_{name}"
    if full not in sys.modules:
        spec = importlib.util.spec_from_file_location(full, ROOT / "core" / f"{name}.py")
        sys.modules[full] = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(sys.modules[full])
    return sys.modules[full]


def chips():
    return _module("chips").every()


def chip(name=None):
    c = _module("chips")
    if not name:
        mine = c.same(core.machine()["cpu"])
        name = next((x["id"] for x in c.every() if c.same(x["id"]) == mine), None)
        if not name:
            raise core.Refused(f"Nobody has filled in the pipeline of {core.machine()['cpu']}. Choose another chip: {', '.join(x['id'] for x in c.every()) or 'none yet'}.")
    try:
        return c.load(name)
    except c.Unknown as e:
        raise core.Refused(str(e))


# ---------------------------------------------------------------- ARM instructions as classes of work

READS_FLAGS = re.compile(r"^(csel|cinc|cset|csinc|csinv|csneg|cinv|cneg|adc|sbc)")
JOINS_FLAGS = ("cmp", "cmn", "tst", "adds", "subs", "ands", "bics")
JOINS_ZERO = re.compile(r"^(add|sub|and|orr|eor|bic|adds|subs|ands)$")


def work(op):
    """The class of work an instruction is (core/FORMAT.md), as (class, "" or "removed", latency of its own or None)."""
    n, base = op.name, op.name.partition(".")[0]
    args = op.args
    if op.kind == "none":
        if base == "mov" and len(args) == 2:
            if re.match(r"[wx]", args[0]) and not arm64.regs(args[1]):
                return ("zero" if re.fullmatch(r"#(0x)?0+|[wx]zr", args[1]) else "constant"), "removed", None
            if args[0][0] == "w":
                return "int", "", None                      # the upper half has to be cleared
            return "move", "removed", None
        return ("zero" if base == "movi" else "nop"), "removed", None
    if op.kind == "branch":
        return ("jump" if n in ("b", "bl", "br", "blr", "ret") else "branch"), "removed" if n == "b" else "", None
    if op.kind in ("load", "store", "atomic"):
        return op.kind, "", None
    if op.kind == "imul":
        return ("madd" if re.match(r"[su]?m(add|sub)", base) else "mul"), "", None
    if op.kind == "sdiv":
        return "div", "", None
    if op.kind == "fdiv":
        return ("fsqrt" if op.lat == "fsqrt" else "fdiv"), "", None if op.lat != "fdiv32" else 8
    if op.kind == "fp":
        if base.startswith(("fcmp", "fccmp")):
            return "fcmp", "", None
        whole = [bool(re.match(r"[wx]\d|[wx]zr", a)) for a in args]
        if whole and whole[0]:
            return "from_fp", "", None
        if any(whole):
            return "to_fp", "", None
        if re.match(r"aes|sha|pmull|eor3|bcax", base):
            return "crypto", "", None
        return {"fadd": "fadd", "fmul": "fmul", "fma": "fma", "mul": "fcvt"}.get(op.lat, "simd"), "", None
    if base in ("bfi", "bfxil", "bfc", "extr", "ror") and base != "ror" or base == "ror" and "#" in op.text:
        return "bits", "", None
    if base.startswith("crc32"):
        return "crc", "", None
    if base in ("movz", "movn"):
        return "constant", "removed", None
    if READS_FLAGS.match(base):
        return "select", "", None
    if "flags" in op.defs:
        return "flags", "", 2 if op.extra else None
    return ("shift" if op.extra else "int"), "", None


def rules(got, which):
    """What this core joins, from the cases of its rule: {"flags", "zero", "aes"} that are joined, and whether that saves a place or a unit."""
    p = next((p for p in got["pipeline"] if p.get("core") == which and p["kind_of"] == "rule" and p.get("saves")), None)
    said = [c["text"] for c in p.get("cases", []) if c["says"] == "joined"] if p else []
    pick = lambda more: {k for k, t in (("flags", "cmp + b.eq"), ("zero", "sub # + cbnz"), ("aes", "aese + aesmc")) if t + more in said}  # noqa: E731
    return {"saves": p["saves"] if p else "place", "what": pick(""), "jumps": pick(", when it jumps")}


def joined(op, before, what):
    """Whether an instruction goes through as one with the one before it, on a core that joins such pairs."""
    if before is None:
        return False
    if op.kind == "branch":
        if "flags" in op.uses:
            return "flags" in what and before.name in JOINS_FLAGS and not before.extra
        return "zero" in what and op.name in ("cbz", "cbnz") and bool(JOINS_ZERO.match(before.name)) and not before.extra and before.defs[:1] == op.uses[:1]
    return "aes" in what and before.name.startswith(("aese", "aesd")) and (op.name.startswith("aes") and "mc" in op.name or op.name.startswith("eor") and "v" in op.args[0]) and before.defs[:1] == op.defs[:1] and bool(before.defs[:1])


def program(ops, turns, rule, seen=None, wrong=None):
    """One turn as the model wants it, with the places its loads and stores touch turn by turn."""
    values, places = cycles._Values(), [[] for _ in ops]
    for t in range(turns):
        for i, op in enumerate(ops):
            if op.mem:
                key, far = values.place(op.mem)
                places[i].append((key, far, op.mem.size))
            values.step(op, t, i)
    out = []
    inner = [i for i, op in enumerate(ops[:-1]) if op.kind == "branch"]
    for i, op in enumerate(ops):
        k, removed, lat = work(op)
        x = {"class": k, "uses": list(op.uses), "defs": list(op.defs), "text": op.text.replace("\t", " "), "slots": op.slots if op.kind in ("load", "store") else 1}
        if x["slots"] > 1:
            x["slots"] = max(1, x["slots"])
        if removed:
            x["removed"] = True
        if lat is not None:
            x["latency"] = lat
        before = ops[i - 1] if i else None
        if i == len(ops) - 1 and joined(op, before, rule["jumps"]):
            x["joined"] = x["pair"] = True                  # the jump back
        elif joined(op, before, rule["what"]):
            x["joined" if rule["saves"] == "place" else "removed"] = x["pair"] = True
        if op.addend:
            x["late_ones"] = [r for r in op.addend if r not in op.defs[1:]]
        if op.kind == "store" and op.args and arm64.regs(op.args[0]):
            x["data"] = arm64.regs(op.args[0])[0]
        if op.kind == "load" and places[i] and op.mem.size in (4, 8, 16) and not op.name.startswith("ldp") and len({(p[0], p[1]) for p in places[i]}) == 1:
            x["hand"] = "steady"                            # one place, turn after turn: this can be handed over by name
        if op.back:
            x["defs"].append(op.back[0])
            x["quick"] = [op.back[0]]
        if op.kind == "branch" and i == len(ops) - 1:
            x["taken"] = True
        if wrong and i == (inner[0] if inner else len(ops) - 1) and op.kind == "branch":
            x["wrong"] = wrong
        if places[i]:
            x["each"] = [{"place": p} for p in places[i]]
        if seen and i in seen:
            x["each"] = seen[i]
        out.append(x)
    return out


def _real(args, built, index, ops, costs, chip_, which):
    """What each load and store of the loop really touched, turn by turn, from a recorded call: {number in the loop: [{place, level}]}, and in words what was done."""
    import memory
    got = memory.trace(**args, count=memory.WINDOW)
    mem = [i for i, op in enumerate(ops) if op.mem]
    rows = {index[i]: i for i in mem}
    steady = {r["row"] for r in got["rows"] if r["strides"] and r["strides"][0]["share"] >= .9 and abs(r["strides"][0]["bytes"]) <= 4096}
    seq = [(row, addr, far) for _, row, addr, far in got["threads"][0]["seen"] if row in rows]
    turns, cut = [], 0
    while cut + len(mem) <= len(seq):
        part = seq[cut:cut + len(mem)]
        if [r for r, _, _ in part] != [index[i] for i in mem]:
            cut += 1                                        # the start of the loop, or a turn that skipped something
            continue
        turns.append(part)
        cut += len(mem)
    if len(turns) < 4:
        raise core.Refused("The first 4,096 loads and stores of the call hold fewer than four whole turns of this loop, so their real places can't be used.")
    out, away = {}, 0
    for j, i in enumerate(mem):
        out[i] = []
        for t in turns:
            row, addr, far = t[j]
            x = {"place": ("memory", addr, ops[i].mem.size)}
            if ops[i].kind == "load" and row not in steady:
                if far < 0 or far >= got["reuse"]["l2_lines"]:
                    x["level"], away = ("memory", costs["memory"]), away + 1
                elif far >= got["reuse"]["l1_lines"]:
                    x["level"], away = ("L2", costs["l2"]), away + 1
            out[i].append(x)
    return out, {"turns": len(turns), "away": away, "text": f"The places are the real ones of the first {len(turns):,} turns, recorded, and used again after that. {away:,} loads of {sum(1 for i in mem if ops[i].kind == 'load') * len(turns):,} go past the first cache. "
                 "Loads that step evenly are taken as fetched ahead of time, which this doesn't check."}


NOTE = "Every load hits the first cache and every branch is guessed right, unless you ask for the real places or for wrong guesses. A branch inside the loop is taken as not jumping, so every instruction shown runs once a turn."


BEHIND = 600                            # cycles the first load takes: enough for the whole core to fill up behind it


def look(built, start, end, chip_=None, which=None, first=0, turns=3, args=None, real=False, wrong=None, behind=False):
    """One loop through a core: the model's result, with rows and words to show it. `behind`: once it has fallen behind, for a loop that then stays so."""
    m, got = _module("model"), chip(chip_)
    if built["arch"] != "arm64":
        raise core.Refused("Only ARM code can be followed through a core so far. Choose the ARM build.")
    if got["programs"] != "arm64":
        raise core.Refused(f"{got['name']} can be drawn, but no program can be followed through it yet: nobody has checked this model against that chip.")
    which = which or got["cores"][0]["id"]
    if which not in [c["id"] for c in got["cores"]]:
        raise core.Refused(f"{got['name']} has these cores: {', '.join(str(c['id']) for c in got['cores'])}.")
    rows = built["rows"]
    if not 0 <= start <= end < len(rows):
        raise core.Refused("Choose a loop in the listing.")
    index = [i for i in range(start, end + 1) if "text" in rows[i]]
    if not index or len(index) > 800:
        raise core.Refused("The view takes a loop of 1 to 800 instructions.")
    calls = [rows[i]["text"].replace("\t", " ") for i in index if re.fullmatch(r"blr?", rows[i]["op"])]
    if calls:
        raise core.Refused(f"This loop calls a function ({calls[0]}), and the model can't see inside a call.")
    ops = [arm64.decode(rows[i]["text"]) for i in index]
    many = max(12, min(MOST // len(ops), 12000 // len(ops) + 8, 3000))
    seen, how = (None, None)
    if real:
        costs = cycles.costs()
        if not costs or not args:
            raise core.Refused("The real places need a run on this Mac, and its measured costs.")
        seen, how = _real(args, built, index, ops, costs, got, which)
    prog = program(ops, many, rules(got, which), seen, wrong)
    first = max(0, min(first, many - turns))
    try:
        r = m.run(got, which, prog, many, keep=(first, turns), held=BEHIND if behind else 0)
        both = None
        if any(op.get("hand") == "steady" for op in prog):  # whether a hand-over is free depends on how the loop falls into groups, and that on how it began
            short = min(many, 400)
            each = [r["cycles"] if on == behind else m.run(got, which, prog, short, held=BEHIND if on else 0)["cycles"] for on in (False, True)]
            both = each if each[1] > 1.05 * each[0] else None
        least = m.least(got, which, prog)
        free = m.run(_endless(got), which, [{**op, "hand": "named"} if op.get("hand") == "steady" else op for op in prog], min(many, 400), keep=(min(many, 400) // 2, 3))
    except m.Refused as e:
        raise core.Refused(str(e))
    least.append({"id": "chain", "cycles": free["cycles"]})
    least = sorted((x for x in least if x["cycles"] > .005), key=lambda x: -x["cycles"])
    least = [x for i, x in enumerate(least) if x["id"] != "units" or not any(y["id"] == "units" and set(y["classes"]) & set(x["classes"]) for y in least[:i])]       # each class of work once, at its tightest
    names = {p["id"]: p["name"] for p in got["pipeline"]}
    info = []
    for i, x in enumerate(r["each"]):
        p = prog[x["i"]]
        info.append({**{k: v for k, v in x.items() if k != "i"}, "row": index[x["i"]], "line": rows[index[x["i"]]]["line"], "text": rows[index[x["i"]]]["text"], "class": p["class"], "how": "joined" if p.get("joined") or p.get("pair") else "removed" if p.get("removed") else "run"})
    lost = {}
    for b in r["because"]:
        if b["op"] is not None:
            lost[b["op"]] = lost.get(b["op"], 0) + b["slots"]
    for i, x in enumerate(info):
        x["lost"] = round(lost.get(i, 0) / max(1, r["slot_total"]), 4)
    said = [{**b, "row": index[b["op"]] if b["op"] is not None else None, "share": round(b["slots"] / max(1, r["slot_total"]), 4), "text": says(b, names, prog, index, rows)} for b in r["because"]]
    merged = {}
    for b in said:                                          # the same reason, from several instructions of one line
        x = merged.setdefault((b["cause"], b["text"]), {**b, "slots": 0, "share": 0})
        x["slots"], x["share"] = x["slots"] + b["slots"], round(x["share"] + b["share"], 4)
    said = sorted(merged.values(), key=lambda b: -b["slots"])
    out = {**{k: r[k] for k in ("kind", "width", "narrow", "turns", "instructions", "cycles", "slots", "slot_total", "queues", "first", "life", "units", "left_out", "total_cycles", "settled")},
           "chip": {"id": got["id"], "name": got["name"]}, "core": which, "start": start, "end": end, "from": first, "because": said, "rows": info, "names": names,
           "least": [{**x, "text": limit(x, names, got, which)} for x in least], "work": {w["id"]: w["name"] for w in got["work"] if w.get("core") == which}}
    out["states"] = both and {"cycles": both, "shown": int(behind), "text": STATES.format(*both)}
    out["behind"] = bool(behind)
    out["unchecked"] = unchecked(got, which)
    out["chain"] = {"cycles": free["cycles"], "rows": [index[i] for i in _links(free["life"])] if free["cycles"] > .02 else []}
    out["holds"] = holds(got, which)
    out["ipc"] = round(len(ops) / r["cycles"], 2) if r["cycles"] else None
    out["headline"] = headline(out)
    out["note"] = NOTE
    out["doubts"] = [t for on, t in ((any(s["handed"] for s in r["life"]), HANDOVER),
                                     (r["cycles"] > least[0]["cycles"] * 1.1 if least else False, "No single limit explains the time: the parts get in each other's way."), (how, how and how["text"])) if on]
    out["sources"] = {"program": {"kind": "modelled", "source": "core/model.py, one cycle at a time. Nothing watched the real core."},
                      "core": {"kind": "measured", "source": f"core/chips/{got['id']}.json: each size and width there has its own kind and source"}}
    if how:
        out["sources"]["places"] = {"kind": "measured", "source": "the addresses of one recorded call (cpu/memory.py)"}
    for s in out["life"]:
        s["row"] = index[s.pop("i")]
        for w in s["waits"]:
            if w.get("op") is not None:
                w["row"] = index[w["op"]]
            w["text"] = wait_says(w, names, prog)
    return out


HANDOVER = ("A load here takes what a store of the loop has just written. On a performance core that costs about 6 cycles if both are renamed in one cycle, and else nothing (4, 8 or 16 bytes, always the same place). "
            "Which it is can differ from run to run in a loop shorter than the core is wide: docs/CORE.md.")


STATES = ("This loop has two steady states, and a run can be in either: {:.2f} cycles a turn while the core keeps up, {:.2f} once it has fallen behind, because then a store and the load of its value come in together. "
          "Which one a run gets isn't predicted.")


def unchecked(got, which):
    """Why a modelled time of this core has no measurement to stand beside, or None."""
    if _module("chips").same(core.machine()["cpu"]) != _module("chips").same(got["id"]):
        return f"No run on {got['name']} has been compared with this model."
    if which != got["cores"][0]["id"]:
        return "Not compared with a measurement yet: macOS runs what is measured here on a performance core. The sizes and rates of this core are measured, the time of a program on it is only modelled."
    return None


def _links(life):
    """The instructions of the longest chain: back from the last result, through what each waited for, until one comes again."""
    at, seen = {(s["turn"], s["i"]): s for s in life if s["done"] is not None}, []
    s = max(at.values(), key=lambda s: s["done"], default=None)
    while s:
        if s["i"] in seen:
            return sorted(seen[seen.index(s["i"]):])
        seen.append(s["i"])
        w = next((w for w in s["waits"] if w["moment"] == "ready"), None)
        s = at.get((w["turn"], w["op"])) if w else None
    return []


def _endless(got):
    """The same core with nothing to run out of: what is left is the chain of results."""
    big = {"value": 10 ** 6, "unit": "", "kind": "modelled", "source": "no limit"}
    keep = []
    for p in got["pipeline"]:
        if p["kind_of"] == "queue" and "held" in p:
            continue
        if p["kind_of"] == "unit":
            p = {**p, "rate": big}
        elif p["kind_of"] == "width" or p["kind_of"] == "rule" and "width" in p:
            p = {**p, "width": {**big, "value": 64}} if "jump" not in p.get("takes", []) else {**p, "width": big}
        keep.append(p)
    return {**got, "pipeline": keep}


def _op(prog, i):
    return prog[i]["text"].split(" ")[0] if i is not None else "?"


def _line(rows, index, i):
    n = rows[index[i]]["line"] if i is not None else None
    return f" on line {n}" if n else ""


def says(b, names, prog, index, rows):
    """Why slots were lost, in a sentence."""
    kind, _, part = b["cause"].partition(":")
    who = f"{_op(prog, b['op'])}{_line(rows, index, b['op'])}"
    if kind == "front":
        return "The core follows one jump a cycle, and this loop is shorter than a cycle's places: the rest stay empty." if part == "jump" else "Nothing had come from the front end."
    if kind == "wait":
        return {"result": f"It starts in order, and the next one waits for {who}.", "unit": f"It starts in order, and the unit {who} needs is taken.", "pair": f"It starts in order, and {who} can't start beside the one before it."}[part]
    if kind == "guess":
        return f"After a wrong guess of {who}: the right instructions weren't there yet."
    full = f"{names.get(part, part)} {'all taken' if 'registers' in names.get(part, part) else 'full'}"
    if b["kind"] == "memory":
        return f"{full}, behind {who}, which waits for {b['what']}."
    if b["kind"] == "place":
        return f"{full}: {who} waits for a place in the {b['what'][0].lower() + b['what'][1:]}."
    if b["kind"] == "unit":
        return f"{full}: {who} waits for a free unit."
    if b["kind"] == "result":
        return f"{full}, behind {who}, which is still being worked out."
    return f"{full}, though {who} is done and leaves next." if b["op"] is not None else f"{full}."


def wait_says(w, names, prog):
    n = w["cycles"]
    c = f"{n} cycle{'' if n == 1 else 's'}"
    if w["kind"] == "unit":
        return f"{c} until a unit was free"
    if w["kind"] == "place":
        return f"{c} until the {w['class'][0].lower() + w['class'][1:]} had a place"
    if w["kind"] == "order":
        return f"{c} until all before it had left"
    if w["kind"] in ("result", "store"):
        return f"{c} for {'the value stored by' if w['kind'] == 'store' else ('the flags' if w.get('reg') == 'flags' else w.get('reg') or 'the result') + ' from'} {_op(prog, w['op'])} of turn {w['turn'] + 1}"
    if w["kind"].startswith("back:"):
        return f"{c} for a place: {names.get(w['kind'][5:], w['kind'][5:])} was full"
    return f"{c} behind others"


def limit(x, names, got, which):
    if x["id"] == "chain":
        return "the longest chain of results, with a core that has no other limit"
    if x["id"] == "jump":
        return "one jump a cycle"
    if x["id"] == "units":
        w = {y["id"]: y["name"].lower() for y in got["work"] if y.get("core") == which}
        return f"{x['use']} of {' and '.join(w.get(k, k) for k in x['classes'])}, for units that take {x['of']:g} a cycle"
    return f"{x['use']} places at {names[x['id']]}, {x['of']} a cycle"


def headline(g):
    used, total = g["slots"].get("used", 0), g["slot_total"] or 1
    top = g["because"][0] if g["because"] else None
    say = f"{used / total:.0%} of the core's places are used."
    if top and used < .97 * total:
        say += f" Most are lost because: {top['text'][0].lower() + top['text'][1:]}"
    return say


FEW = 64                                # turns a call: with fewer, the steady time may never be reached


def holds(got, which):
    """How many instructions the core has between renaming and leaving at most, or None when nobody says."""
    for p in got["pipeline"]:
        if p["core"] == which and "all" in p.get("takes", ()) and (p.get("held") or [None])[-1] == "retired":
            size, packs = ((p.get(k) or {}).get("value") for k in ("size", "packs"))
            return size * (packs or 1) if isinstance(size, (int, float)) else None


def weigh(c, got):
    """What a measured time says about this modelled one."""
    over = c["cycles"] - got["cycles"]
    unexplained = round(max(0.0, over), 3)
    says = (f"{over:.2f} of the {c['cycles']:.2f} measured cycles a turn aren't explained by the model." if over > .03 * c["cycles"] else
                 f"The model is {-over:.2f} cycles a turn slower than the real core, so something it holds back really goes faster." if over < -.03 * c["cycles"] else "The model and the run agree within 3%.")
    if over < -.03 * c["cycles"] and c.get("turns", FEW) < FEW:
        says = f"The model is {-over:.2f} cycles a turn slower than the real core. A call takes only {c['turns']:,} turns of this loop, and the model's time is for one that goes on: a call can end before the queues have filled."
    elif over < -.03 * c["cycles"] and c.get("turns") and got.get("holds") and -over / got["cycles"] * c["turns"] * got["instructions"] <= got["holds"]:
        says = (f"The model is {-over:.2f} cycles a turn slower than the real core. The next call can start while the last one is still being worked out, and this core holds up to {got['holds']:,} instructions at once. "
                f"A call is {c['turns'] * got['instructions']:,}, so that is enough to explain it. Measure a longer call to check the model.")
    return {"unexplained": unexplained, "says": says}


def compare(args, built, start, end, got):
    """The whole call measured here, over the turns the loop took. What the model has no cycles for becomes `unexplained`."""
    c = cycles.compare(args, built, start, end, {"cycles": got["cycles"]})
    if c.get("cycles") is None:
        return c
    if got.get("states"):
        near = min((0, 1), key=lambda i: abs(got["states"]["cycles"][i] - c["cycles"]))
        c["state"] = near
        if near != got["states"]["shown"]:                  # the other state is what ran: no gap to explain here
            c["says"] = f"This run is nearer the loop's other steady state, {got['states']['cycles'][near]:.2f} cycles a turn."
            c["unexplained"] = 0
            return c
    return {**c, **weigh(c, got)}


def whole_chip(name=None):
    got = chip(name)
    return {**got, "chips": chips()}
