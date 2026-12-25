"""How long a loop would take if every load hit the first cache and every branch were predicted: a small out-of-order core with this
chip's measured latencies and widths. Reading the result as time is a model; the counters say how far the real run is from it."""
from __future__ import annotations

import re
import subprocess
from collections import defaultdict
from dataclasses import dataclass, field

ROB = 630                       # Apple doesn't publish it; public measurements of these cores put it near this
REG = re.compile(r"\b([wxbhsdqv])(\d+)\b|\b(sp|wsp|fp|lr)\b")
SCALAR_FP = re.compile(r"^[hsd]\d+")
BRANCHES = re.compile(r"^(b|b\.\w+|cbz|cbnz|tbz|tbnz|bl|blr|br|ret)$")
ATOMIC = re.compile(r"^(ld(add|clr|set|eor|smax|smin|umax|umin)|swp|cas|st(add|clr|set|eor)|ldaxr|ldxr|stlxr|stxr)")


@dataclass
class Op:
    addr: int
    name: str
    text: str                    # operands
    defs: tuple = ()
    uses: tuple = ()
    late: tuple = ()             # (register, extra) results that come sooner or later than the main one
    kind: str = "int"            # which execution units
    slots: int = 1
    lat: str = "int"             # a key of costs()["lat"]
    extra: float = 0
    mem: str = ""                # the address expression of a load or a store
    data: str = ""               # f32x4, i8, … when it is arithmetic on data
    target: int | None = None
    line: tuple = ()


def _regs(text):
    out = []
    for m in REG.finditer(text):
        if m[3]:
            out.append("sp" if m[3] in ("sp", "wsp") else {"fp": "r29", "lr": "r30"}[m[3]])
        elif m[1] in "wx":
            out.append("r" + m[2])
        else:
            out.append("v" + m[2])
    return tuple(out)


def _split(text):
    out, depth, cur = [], 0, ""
    for c in text:
        depth += c in "[{"
        depth -= c in "]}"
        if c == "," and not depth:
            out.append(cur.strip())
            cur = ""
        else:
            cur += c
    return [*out, cur.strip()] if cur.strip() else out


def decode(addr, name, text) -> Op:
    text = re.sub(r"\s*(;|//|<).*", "", text).strip()
    parts = _split(text)
    base, _, arr = name.partition(".")
    if arr and not base == "b":                 # Apple's syntax: fadd.4s v0, v1, v2
        parts = [re.sub(r"^v(\d+)$", rf"v\1.{arr}", p) for p in parts]
        name = base
    op = Op(addr, name, ", ".join(parts))
    vector = bool(re.search(r"\bv\d+\.\d*[bhsd]", op.text)) and not re.search(r"\]$", parts[0] if parts else "")
    regs = [_regs(p) for p in parts]
    first, rest = (regs[0] if regs else ()), tuple(r for x in regs[1:] for r in x)
    if name in ("nop", "hint", "dmb", "isb", "yield", "prfm", "bti"):
        op.kind, op.lat = "none", "zero"
        return op
    if BRANCHES.match(name):
        op.kind = "branch"
        op.uses = ("flags",) if name.startswith("b.") else _regs(parts[0]) if name[0] in "ct" else ()
        t = re.search(r"0x([0-9a-f]+)$", text)
        op.target = int(t[1], 16) if t and name not in ("bl",) else None
        return op
    if ATOMIC.match(name):
        op.kind, op.lat, op.mem = "atomic", "atomic", parts[-1]
        op.uses = tuple(r for x in regs for r in x)
        op.defs = regs[1] if name.startswith("ld") and len(regs) > 2 else first
        return op
    if name.startswith(("ld", "st")):
        at = next((i for i, p in enumerate(parts) if p.startswith("[")), len(parts) - 1)
        mem, values, where = parts[at], tuple(r for x in regs[:at] for r in x), _regs(parts[at])
        back = where[:1] if mem.endswith("!") or at + 1 < len(parts) else ()
        op.mem = mem.rstrip("!")
        big = sum(max(1, {"q": 1}.get(p.lstrip("{ ")[0], 0)) for p in parts[:at]) if parts[0].lstrip("{ ")[0] in "qv" else 1
        if parts[0].startswith("{"):
            big = max(1, len(values))
        op.slots = big
        if name.startswith("ld"):
            op.kind, op.lat, op.defs, op.uses = "load", "load", values, where + (where[1:] if back else ())
        else:
            op.kind, op.lat, op.uses = "store", "zero", values + where
        op.late = tuple((r, "int") for r in back)
        return op
    fp = bool(parts) and (parts[0][0] in "vbhsdq" and bool(re.match(r"[vbhsdq]\d", parts[0])) or name.startswith(("fcmp", "fccmp")))
    from_fp = any(re.match(r"[vbhsdq]\d", p) for p in parts)
    op.defs, op.uses = first, rest
    if name in ("cmp", "cmn", "tst", "ccmp", "ccmn", "fcmp", "fcmpe", "fccmp"):
        op.defs, op.uses = ("flags",), first + rest + (("flags",) if "ccm" in name else ())
    elif name in ("subs", "adds", "ands", "bics", "negs", "adcs", "sbcs"):
        op.defs = first + ("flags",)
    if name.startswith(("csel", "cinc", "cset", "csinc", "csinv", "csneg", "cinv", "cneg", "fcsel", "adc", "sbc")):
        op.uses += ("flags",)
    if name in ("movk", "bfi", "bfxil", "ins", "mla", "mls", "fmla", "fmls", "bsl", "bit", "bif", "sdot", "udot") or name.endswith(("mlal", "mlal2", "abal", "adalp", "aba")) \
            or name == "mov" and parts[0].endswith("]"):
        op.uses += first
    if fp or from_fp:
        op.kind, op.lat = "fp", "vint"
        size = re.search(r"\.(\d*)([bhsd])", parts[0])
        lanes = size and size[1] or ""
        letter = size[2] if size else parts[0][0] if parts[0][0] in "bhsd" else "s"
        if name.startswith(("fdiv", "fsqrt")):
            op.kind = "fdiv"
            op.lat = "fsqrt" if name.startswith("fsqrt") else "fdiv64" if letter == "d" else "fdiv32"
        elif name.startswith(("fmadd", "fmsub", "fnmadd", "fnmsub", "fmla", "fmls")):
            op.lat = "fma"
        elif name.startswith(("fmul", "fnmul", "mul", "mla", "mls", "smull", "umull", "smlal", "umlal", "sqdmul", "sdot", "udot", "pmul")):
            op.lat = "fmul" if name[0] == "f" else "mul"
        elif name.startswith(("fadd", "fsub", "fabd", "faddp")):
            op.lat = "fadd"
        elif name.startswith(("scvtf", "ucvtf", "fcvt", "frint")):
            op.lat, op.extra = "mul", 3 if re.match(r"[wx]", parts[0]) or re.match(r"[wx]", parts[-1]) else 0
        elif name in ("fmov", "umov", "smov", "mov", "dup") and any(re.match(r"[wx]", p) for p in parts):
            op.lat = "mul"
        elif name in ("fmov", "movi", "mvni") and not rest or name == "mov" and len(parts) == 2 and not re.search(r"\[", op.text):
            op.lat = "zero"
            if name == "mov" or name == "movi" and re.fullmatch(r"#(0x)?0+", parts[-1]):
                op.kind = "none"                # clearing or copying a whole register is done while renaming; other constants take a unit
        if op.lat != "zero" and name not in ("fmov", "umov", "smov", "mov", "dup", "ins"):
            op.data = ("f" if name[0] == "f" or "cvtf" in name else "i") + letter + (("x" + lanes) if vector and lanes else "")
        if fp is False or name in ("fcmp", "fccmp", "fcmpe"):
            op.lat = op.lat if op.lat != "zero" else "vint"
    elif name in ("sdiv", "udiv"):
        op.kind, op.lat, op.data = "sdiv", "sdiv", "i"
    elif name in ("mul", "madd", "msub", "smull", "umull", "smulh", "umulh", "mneg", "smaddl", "umaddl", "smsubl", "umsubl", "smnegl", "umnegl"):
        op.lat, op.kind, op.data = "mul", "imul", "i"
        if len(regs) == 4:                       # what it adds is needed only at the end: chains of it cost one cycle
            op.late = tuple((r, "last") for r in regs[3])
    elif name == "mov" and len(parts) == 2:
        op.lat, op.kind = "zero", "none"
    else:
        op.data = "i"
        shift = re.search(r"\b(lsl|lsr|asr|ror) #(\d+)$", op.text)
        if len(parts) >= 4 and shift and int(shift[2]) and not (shift[1] == "lsl" and int(shift[2]) <= 4 and name in ("add", "sub")) or re.search(r"[su]xt[bhwx]", op.text) and len(parts) >= 3:
            op.extra = 1
    return op


def simulate(ops, costs, carried=True, without=(), turns=48, handed="forward", chained=True) -> float:
    """Cycles an iteration once it has settled. `carried=False` lets every turn start fresh. `chained=False` lets nothing wait for a value at all,
    which leaves only the widths: the two differ when one turn is longer than the core can look ahead. `handed` is the
    price of loading what was just stored: this has no single cost, so `forward_low` gives the other end of its range."""
    lat = dict(costs["lat"], zero=0, atomic=costs["atomic"])
    ports = {"int": costs["ports"]["int"], "fp": costs["ports"]["fp"], "load": costs["ports"]["load"], "store": costs["ports"]["store"],
             "moves": costs["ports"]["moves"], "imul": 2,
             "branch": 2, "fdiv": costs["ports"]["fdiv"], "sdiv": costs["ports"]["sdiv"], "atomic": 1 / costs.get("atomic_next", costs["atomic"])}
    if "atomic" in without:
        lat["atomic"], ports["atomic"] = lat["int"], ports["store"]
    if "divide" in without:
        lat.update(fdiv64=lat["fmul"], fdiv32=lat["fmul"], fsqrt=lat["fmul"], sdiv=lat["mul"])
        ports.update(fdiv=ports["fp"], sdiv=2)
    width = costs["ports"]["width"]
    used = {k: defaultdict(float) for k in ports}
    ready, stored, version, retire, marks = {}, {}, defaultdict(int), [], []
    clock, count, last, back = 0.0, 0, 0.0, 0.0
    turns = max(12, min(turns, 6000 // max(1, len(ops)) + 8))
    for turn in range(turns):
        if not carried:
            ready = {}
            stored = {}
        prev = None
        for op in ops:
            fused = op.kind == "branch" and prev is not None and prev.name in ("cmp", "subs", "cmn", "tst", "adds", "ands")
            if not fused:
                clock += 1 / width
            count += 1
            if len(retire) >= ROB:
                clock = max(clock, retire[-ROB])
            sooner = dict(op.late)
            t = clock
            for r in op.uses if chained else ():
                need = ready.get(r, 0)
                if sooner.get(r) == "last":
                    need -= lat[op.lat] - 1
                t = max(t, need)
            cost = lat[op.lat] + op.extra
            place = (op.mem, tuple(version[r] for r in _regs(op.mem))) if op.mem else None      # the same words mean the same place until a register changes
            if op.kind == "load" and place in stored and chained:
                # without a hand-over the value would stay in a register: it is still waited for, but costs nothing more
                t = max(t, stored[place] - 1)
                cost = 0 if "forward" in without else lat.get(handed, lat["forward"])
            if op.kind == "atomic" and place in stored and chained and "atomic" not in without:
                t = max(t, stored[place] - 1)       # two locked operations on one place take turns; on two places they overlap
            for kind in () if fused else (op.kind, "moves") if op.kind in ("load", "store") else (op.kind,) if op.kind in ports else ():
                cap, need, c = ports[kind], op.slots, int(t)
                u = used[kind]
                if cap >= 1:
                    while u[c] + 1 > cap and u[c] > 0 and cap - u[c] < 0.5:
                        c += 1
                    k = c
                    while need > 0:                     # what doesn't fit this cycle takes the next
                        take = min(need, max(0, cap - u[k]))
                        u[k] += take
                        need -= take
                        k += 1
                    c = k - 1 if op.slots > cap else c
                elif cap > 0.9:                         # one unit that takes one each cycle
                    while u[c]:
                        c += 1
                    u[c] = 1
                else:                                   # a unit that is busy for several cycles
                    c = max(t, u[-1])
                    u[-1] = c + op.slots / cap
                t = max(t, c)
            end = t + cost
            for r in op.defs:
                ready[r] = end
                version[r] += 1
            for r, k in op.late:
                if k == "int":
                    ready[r] = max(clock, ready.get(r, 0)) + lat["int"]        # the address moves on without waiting for the data
                    version[r] += 1
            if op.kind in ("store", "atomic") and place:
                stored[place] = end + 1
            last = max(last, end)
            retire.append(last)
            prev = op
        marks.append(last)
        if ops[-1].kind == "branch":            # one taken branch a cycle: the next turn starts in the next one
            clock = max(clock, back + 1)
            back = clock
    half = turns // 2
    return (marks[-1] - marks[half]) / (turns - 1 - half)


def disassemble(binary) -> dict:
    return read(subprocess.run(["/usr/bin/objdump", "-d", "--no-show-raw-insn", str(binary)], capture_output=True, text=True, timeout=60).stdout)


def read(text) -> dict:
    """function -> [Op], from objdump's words."""
    got, cur = {}, None
    for line in text.splitlines():
        m = re.match(r"^([0-9a-f]+) <(.+)>:", line)
        if m:
            cur = got.setdefault(m[2].removeprefix("_"), [])
            continue
        m = re.match(r"^\s*([0-9a-f]+):\s+(\S+)\s*(.*)$", line)
        if m and cur is not None:
            cur.append(decode(int(m[1], 16), m[2], m[3]))
    return got


SIZES = {"b": 1, "h": 2, "s": 4, "w": 4, "d": 8, "x": 8, "q": 16}


def moved(op) -> int:
    """Bytes a load or a store moves."""
    if op.kind not in ("load", "store", "atomic") or not op.text:
        return 0
    first = op.text.lstrip("{ ")
    if first.startswith("v"):
        m = re.match(r"v\d+\.(\d*)([bhsd])", first)
        return (int(m[1] or 1) * SIZES[m[2]] if m else 16) * op.slots
    size = SIZES.get(first[0], 8)
    end = re.match(r"(?:ld|st)\w*?(b|h|sw)$", op.name)
    if end and first[0] in "wx":
        size = {"b": 1, "h": 2, "sw": 4}[end[1]]
    return size * (2 if op.name.startswith(("ldp", "stp", "ldnp", "stnp")) else 1)


@dataclass
class Region:
    """A loop without the loops inside it, or a function without its loops: the code whose samples belong together."""
    function: str
    ops: list
    lo: int
    hi: int
    loop: bool
    inner: bool = True
    core: float = 0             # cycles a turn with all data at hand and every branch predicted
    parts: dict = field(default_factory=dict)       # that, by cause
    soft: float = 0             # the part of it that may not be there: a stored value is at times handed over without a wait
    ideal: float = 0            # cycles a turn if it were vector and nothing waited
    lanes: int = 1              # how many times wider it could be, when it is one at a time
    reason: str = ""


def regions(function, ops) -> list[Region]:
    at = {o.addr: i for i, o in enumerate(ops)}
    spans = {}
    for i, o in enumerate(ops):
        if o.kind == "branch" and o.target in at and at[o.target] <= i:
            a = at[o.target]
            spans[a] = max(spans.get(a, 0), i)
    out = [Region(function, ops[a:b + 1], ops[a].addr, ops[b].addr, True) for a, b in spans.items()]
    out.append(Region(function, ops, ops[0].addr, ops[-1].addr, False))
    for x in out:
        inside = [y for y in out if y is not x and y.loop and x.lo <= y.lo and y.hi <= x.hi and (y.lo, y.hi) != (x.lo, x.hi)]
        x.inner = not inside
        x.ops = [o for o in x.ops if not any(y.lo <= o.addr <= y.hi for y in inside)]
    return out


def one_at_a_time(region) -> int:
    """How many elements a vector would hold, when the loop's arithmetic is on single ones; otherwise 1."""
    data = [o for o in region.ops if o.data]
    if not region.loop or not region.inner or any("x" in o.data for o in data) or any(o.slots > 1 or o.text.lstrip("{ ")[:1] in "qv" for o in region.ops if o.mem):
        return 1
    if any(o.name in ("bl", "blr") or o.kind == "atomic" for o in region.ops):
        return 1
    sizes = [moved(o) for o in region.ops if o.kind in ("load", "store") and "sp" not in o.mem and not fixed_place(o, region)]
    return 16 // max(sizes) if sizes and max(sizes) <= 8 else 1


def least(r, costs) -> float:
    """The fewest cycles a turn's work could take here, in vectors, unrolled, with nothing waiting: its operations over the width of the units
    that do them. A multiply and the add after it count as one. What only serves working one at a time, such as taking a vector apart, is left out."""
    if not r.loop or not r.inner or chases(r) or any(o.kind == "atomic" or o.name in ("bl", "blr") for o in r.ops):
        return r.ideal
    lanes = max(r.lanes, width_free(r))
    addresses = {x for o in r.ops if o.mem for x in _regs(o.mem)}      # stepping an index isn't work: unrolling shares one step among many
    work = [o for o in r.ops if o.data == "i" and "flags" not in o.defs and not set(o.defs) & addresses]
    ports, fp, times, adds, whole, wholes = costs["ports"], 0.0, 0.0, 0.0, 0.0, 0.0
    for o in r.ops:
        if o.name in ("mov", "dup", "ins", "umov", "smov", "fmov", "movi") or o.kind in ("load", "store", "branch", "none") or not o.data or "flags" in o.defs:
            continue
        if o.data == "i":
            # each at its own width, so that 32-bit work with one 64-bit step stays mostly 32, and no wider than the data: bytes are worked on in 32-bit registers
            whole += o in work and min(SIZES.get(o.text[:1], 8) / 16, 1 / lanes)
            continue
        n = 1 if "x" in o.data else SIZES[o.data[-1]] / 16
        fp += n
        times += n * (o.name in ("fmul", "fnmul"))
        adds += n * (o.name in ("fadd", "fsub"))
    fp += (whole if lanes > 1 else 0) - min(times, adds)
    wholes = len(work) if lanes == 1 else 0
    loads, stores = (sum(moved(o) for o in r.ops if o.kind == k and "sp" not in o.mem and not fixed_place(o, r)) / 16 for k in ("load", "store"))
    got = max(fp / ports["fp"], loads / ports["load"], stores / ports["store"], (loads + stores) / ports["moves"], wholes / ports["int"], (fp + loads + stores) / ports["width"])
    return min(got, r.ideal) if got else r.ideal


def width_free(r) -> int:
    """How many elements a vector would hold if the chain between them were broken: for the best this loop could do, not for its causes."""
    data = {o.data for o in r.ops if o.data and o.data != "i"}
    if not r.loop or not r.inner or chases(r) or data and all("x" in d for d in data):
        return 1
    if data:
        return 16 // max(SIZES[d[-1]] for d in data if "x" not in d)
    # whole numbers: the width of the registers it works in, leaving out those that only make addresses
    addresses = {x for o in r.ops if o.mem for x in _regs(o.mem)}
    sizes = [SIZES[o.text[0]] for o in r.ops if o.data == "i" and o.text[:1] in ("w", "x") and not set(o.defs) & addresses and "flags" not in o.defs]
    return 16 // max(sizes) if sizes and any(o.kind in ("load", "store") for o in r.ops) else 1


def remainder_cost(r, costs) -> float:
    """Cycles a turn that replacing whole-number divisions would add: to and from floating point, two multiplies, a subtraction and
    two corrections of a compare and a select each. That is nine instructions, of which four need the floating-point units."""
    n = sum(1 for o in r.ops if o.kind == "sdiv")
    return n * max(9 / costs["ports"]["width"], 4 / costs["ports"]["fp"], 2 / 2)


def analyse(r, costs, remarks=(), again=True) -> Region:
    """Split the time a turn takes with everything at hand. `remarks` are the vectorizer's words about this loop's lines. Without `again` nothing
    is handed from one turn to the next: for a function, whether one call waits for the last isn't in its own code."""
    ops = [o for o in r.ops if o.name not in ("nop", "hint")]
    if not ops:
        return r
    core = simulate(ops, costs, carried=again)
    width = min(core, simulate(ops, costs, carried=False, without=("divide", "atomic")))
    # a long chain within one turn, or in code without a loop, starts fresh and is still slow: the core can't look ahead far enough to overlap
    # it with the next. A small difference is only how well the operations pack
    free = min(width, simulate(ops, costs, carried=False, without=("divide", "atomic"), chained=False))
    width = free if width - free > 0.1 * core else width
    p, left = {}, core - width
    for cause, there in (("divide", any(o.kind in ("fdiv", "sdiv") for o in ops)), ("atomic", any(o.kind == "atomic" for o in ops)),
                         ("forward", any(o.kind == "store" for o in ops) and any(o.kind == "load" for o in ops))):
        p[cause] = min(left, max(0.0, core - simulate(ops, costs, carried=again, without=(cause,)))) if there else 0.0
        left -= p[cause]
    r.core, r.ideal = core, width
    r.soft = min(p["forward"], max(0.0, core - simulate(ops, costs, carried=again, handed="forward_low"))) if p["forward"] else 0.0
    r.parts = {"divide": p["divide"], "sync": p["atomic"], "store_order": p["forward"], "dependency": max(0.0, left)}
    words = " ".join(remarks)
    lanes = one_at_a_time(r)
    if lanes > 1 and "reduction" not in words and "not beneficial" not in words and not chases(r):
        r.lanes, r.reason = lanes, next((x for x in remarks if x.startswith("loop not vectorized: ")), "").removeprefix("loop not vectorized: ")
        r.ideal = width / lanes
        r.parts["scalar"] = width - r.ideal
        width = r.ideal
    r.parts["compute"] = width
    return r


def guesses_from_memory(r) -> bool:
    """Do the loop's own branches depend on what was just loaded? Then a wrong guess is found out a load later."""
    known = {d for o in r.ops if o.kind == "load" for d in o.defs}
    for o in r.ops:
        if o.kind == "branch" and (o.name[:2] in ("cb", "tb") and set(o.uses) & known or o.name.startswith("b.") and "flags" in known):
            return True
        if "flags" in o.defs:
            known = known | {"flags"} if set(o.uses) & (known - {"flags"}) else known - {"flags"}
    return False


def fixed_place(o, r) -> bool:
    """Is this load or store at one address for the whole loop, such as a setting that is read again every turn?"""
    changing = {d for x in r.ops for d in (*x.defs, *(k for k, _ in x.late))}
    return bool(o.mem) and not set(_regs(o.mem)) & changing


def chases(r) -> bool:
    """Does an address come from what was just loaded? Then the next one can't be fetched early."""
    loaded = set()
    for _ in range(2):                              # twice, for what one turn hands to the next
        for o in r.ops:
            if o.kind == "load" and set(_regs(o.mem)) & loaded:
                return True
            mine = o.kind == "load" and not fixed_place(o, r) or bool(set(o.uses) & loaded)
            loaded = loaded | set(o.defs) if mine else loaded - set(o.defs)
    return False
