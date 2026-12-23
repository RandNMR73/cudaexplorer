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


def simulate(ops, costs, carried=True, cheap_divide=False, turns=48) -> float:
    """Cycles an iteration once it has settled. `carried=False` lets every turn start fresh, which leaves only the widths."""
    lat = dict(costs["lat"], zero=0, atomic=costs["atomic"])
    ports = {"int": costs["ports"]["int"], "fp": costs["ports"]["fp"], "load": costs["ports"]["load"], "store": costs["ports"]["store"], "imul": 2,
             "branch": 2, "fdiv": costs["ports"]["fdiv"], "sdiv": costs["ports"]["sdiv"], "atomic": 1 / costs["atomic"]}
    if cheap_divide:
        lat.update(fdiv64=lat["fmul"], fdiv32=lat["fmul"], fsqrt=lat["fmul"], sdiv=lat["mul"])
        ports.update(fdiv=ports["fp"], sdiv=2)
    width = costs["ports"]["width"]
    used = {k: defaultdict(float) for k in ports}
    ready, stored, retire, marks = {}, {}, [], []
    clock, count, last = 0.0, 0, 0.0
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
            for r in op.uses:
                need = ready.get(r, 0)
                if sooner.get(r) == "last":
                    need -= lat[op.lat] - 1
                t = max(t, need)
            cost = lat[op.lat] + op.extra
            if op.kind == "load" and op.mem in stored:
                t = max(t, stored[op.mem] - 1)
                cost = lat["forward"]
            if op.kind in ports and not fused:
                cap, need, c = ports[op.kind], op.slots, int(t)
                u = used[op.kind]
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
                else:                                   # a unit that is busy for several cycles
                    c = max(t, u[-1])
                    u[-1] = c + op.slots / cap
                t = max(t, c)
            end = t + cost
            for r in op.defs:
                ready[r] = end
            for r, k in op.late:
                if k == "int":
                    ready[r] = t + lat["int"]
            if op.kind == "store":
                stored[op.mem] = end + 1
            last = max(last, end)
            retire.append(last)
            prev = op
        marks.append(last)
    half = turns // 2
    return (marks[-1] - marks[half]) / (turns - 1 - half)


def disassemble(binary) -> dict:
    """function -> [Op], from Xcode's or Homebrew's objdump."""
    out = subprocess.run(["/usr/bin/objdump", "-d", "--no-show-raw-insn", str(binary)], capture_output=True, text=True, timeout=60).stdout
    got, cur = {}, None
    for line in out.splitlines():
        m = re.match(r"^([0-9a-f]+) <(.+)>:", line)
        if m:
            cur = got.setdefault(m[2].removeprefix("_"), [])
            continue
        m = re.match(r"^\s*([0-9a-f]+):\s+(\S+)\s*(.*)$", line)
        if m and cur is not None:
            cur.append(decode(int(m[1], 16), m[2], m[3]))
    return got


@dataclass
class Loop:
    function: str
    ops: list
    inner: bool = True
    core: float = 0             # cycles a turn with all data at hand
    width: float = 0            # of which the machine's widths alone need this
    divide: float = 0           # and this is lost to dividing
    remarks: list = field(default_factory=list)

    @property
    def lo(self):
        return self.ops[0].addr

    @property
    def hi(self):
        return self.ops[-1].addr


def loops(function, ops) -> list[Loop]:
    at = {o.addr: i for i, o in enumerate(ops)}
    spans = {}
    for i, o in enumerate(ops):
        if o.kind == "branch" and o.target in at and at[o.target] <= i and o.name != "ret":
            a = at[o.target]
            spans[a] = max(spans.get(a, 0), i)
    out = [Loop(function, ops[a:b + 1]) for a, b in spans.items()]
    for x in out:
        x.inner = not any(y is not x and x.lo <= y.lo and y.hi <= x.hi for y in out)
    return out


def analyse(loop, costs) -> Loop:
    ops = [o for o in loop.ops if o.kind != "none" or o.lat == "zero"]
    loop.core = simulate(ops, costs)
    loop.width = simulate(ops, costs, carried=False)
    if any(o.kind in ("fdiv", "sdiv") for o in ops):
        loop.divide = max(0.0, loop.core - simulate(ops, costs, cheap_divide=True))
    loop.width = min(loop.width, loop.core)
    return loop
