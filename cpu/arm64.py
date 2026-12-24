"""What one ARM instruction reads, writes and needs, from its words in a listing, in Apple's syntax or GNU's.

For the cycle-by-cycle view (cycles.py) and the memory map (memory.py). The classes and which latency each takes follow the CPU profiler's
own reading of the same instructions (perf/backends/cpu/pipeline.py), so the two tools give the same price to the same instruction.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

REG = re.compile(r"\b([wxbhsdqv])(\d+)\b|\b(sp|wsp|fp|lr|xzr|wzr)\b")
SIZE = {"b": 1, "h": 2, "s": 4, "w": 4, "d": 8, "x": 8, "q": 16}
BRANCH = re.compile(r"^(b|b\.\w+|b(?:eq|ne|cs|hs|cc|lo|mi|pl|vs|vc|hi|ls|ge|lt|gt|le)|cbz|cbnz|tbz|tbnz|bl|blr|br|ret)$")
ATOMIC = re.compile(r"^(ldadd|ldclr|ldeor|ldset|ld[su]max|ld[su]min|swp|cas|stadd|stclr|steor|stset|st[su]max|st[su]min)")
EXCLUSIVE = re.compile(r"^(ld|st)[al]?x[rp]")


@dataclass
class Op:
    text: str
    name: str = ""
    args: list = field(default_factory=list)
    defs: tuple = ()
    uses: tuple = ()
    kind: str = "int"           # which units: int, imul, branch, fp, fdiv, sdiv, load, store, atomic, or none
    lat: str = "int"            # which measured latency it takes
    extra: float = 0            # cycles on top of it
    slots: int = 1              # how many turns of a unit it takes
    addend: tuple = ()          # operands wanted only for the last cycle: what a multiply-add adds
    back: tuple = ()            # (register, bytes) a pointer it also moves; bytes None when a register says how far
    mem: "Mem | None" = None


@dataclass
class Mem:
    base: str = ""              # as written: x8, sp
    index: str = ""             # as written: x9, w9
    extend: str = ""            # "lsl #3", "sxtw #2"
    offset: str = ""            # a number or a symbol, as written, without '#'
    size: int = 0               # bytes
    does: str = "r"             # r, w or rw


def regs(text):
    """Registers named in some words. w8 and x8 are one register, and so are s0, d0, q0 and v0. The zero register is none."""
    out = []
    for m in REG.finditer(text):
        if m[3]:
            if m[3] in ("xzr", "wzr"):
                continue
            out.append("sp" if m[3] in ("sp", "wsp") else {"fp": "x29", "lr": "x30"}[m[3]])
        else:
            out.append(("x" if m[1] in "wx" else "v") + m[2])
    return tuple(out)


def split(text):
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


def _bytes(name, args):
    """How many bytes a load or a store moves."""
    base, _, arrangement = name.partition(".")
    first = args[0]
    if first.startswith("{"):
        lane = re.search(r"\}\s*\[\d+\]", first)
        shape = arrangement or (re.search(r"\.(\d*[bhsd])", first) or [0, "16b"])[1]
        got = re.fullmatch(r"(\d*)([bhsd])", shape)
        many = len(re.findall(r"\bv\d+", first))
        if "-" in first:
            a, b = map(int, re.findall(r"\bv(\d+)", first)[:2])
            many = (b - a) % 32 + 1
        one = SIZE[got[2]]
        return many * (one if lane or re.fullmatch(r"ld\dr", base) else int(got[1] or 1) * one)
    if EXCLUSIVE.match(base) and base.startswith("st"):
        first = args[1]                                     # the first is whether it worked
    letter = first[0] if re.match(r"[wxbhsdq]\d|[wx]zr", first) else "x"
    size = SIZE[letter]
    if letter in "wx":
        size = 4 if base.endswith("sw") else 1 if base.endswith("b") else 2 if base.endswith("h") else size
    pair = re.match(r"(ldp|stp|ldnp|stnp|casp)", base) or re.match(r"(ld|st)[al]?xp", base)
    return size * (2 if pair else 1)


def address(name, args):
    """The place in memory an instruction touches, or None."""
    base = name.partition(".")[0]
    if not re.match(r"(ld|st|cas|swp)", base) or not args:
        return None
    at = next((i for i, a in enumerate(args) if a.startswith("[")), None)
    if at is None:
        return Mem(offset=args[-1], size=_bytes(name, args), does="r")          # a literal beside the code
    inner = split(args[at].rstrip("!").strip("[]"))
    m = Mem(base=inner[0], size=_bytes(name, args))
    if len(inner) > 1:
        if re.fullmatch(r"[wx]\d+|[wx]zr", inner[1]):
            m.index, m.extend = inner[1], inner[2] if len(inner) > 2 else ""
        else:
            m.offset = inner[1].lstrip("#")
    m.does = "rw" if ATOMIC.match(base) or EXCLUSIVE.match(base) and base.startswith("ld") else "r" if base.startswith("ld") else "w"
    return m


def number(text):
    try:
        return int(text, 0)
    except ValueError:
        return None


def decode(text):
    """An instruction as a listing has it: name, a tab, operands."""
    name, _, rest = text.partition("\t")
    name = name.strip()
    args = split(rest.strip())
    base, _, arrangement = name.partition(".")
    if arrangement and base != "b":                         # Apple writes fadd.4s v0, v1, v2
        args_ = [re.sub(r"^v(\d+)$", rf"v\1.{arrangement}", a) for a in args]
    else:
        args_, base = args, name if base == "b" else base
    op = Op(text, name, args)
    each = [regs(a) for a in args_]
    first, others = each[0] if each else (), tuple(r for x in each[1:] for r in x)
    if base in ("nop", "hint", "dmb", "dsb", "isb", "yield", "prfm", "prfum", "bti") or not name:
        op.kind, op.lat = "none", "zero"
        return op
    if BRANCH.match(base):
        op.kind = "branch"
        op.uses = ("flags",) if base.startswith("b.") or re.fullmatch(r"b(eq|ne|cs|hs|cc|lo|mi|pl|vs|vc|hi|ls|ge|lt|gt|le)", base) else first if base[0] in "ct" else ()
        return op
    op.mem = address(name, args)
    if op.mem:
        at = next((i for i, a in enumerate(args) if a.startswith("[")), len(args) - 1)
        values, where = tuple(r for x in each[:at] for r in x), each[at] if op.mem.base else ()
        if op.mem.does == "rw":
            op.kind, op.lat, op.uses = "atomic", "atomic", values + where
            op.defs = each[1] if base.startswith("ld") and at > 1 else first
            return op
        moved = args[at].endswith("!") or at + 1 < len(args)
        if moved:
            by = number(args[at + 1].lstrip("#")) if at + 1 < len(args) else number(op.mem.offset or "0")
            op.back = (where[0], by)
            where += each[at + 1] if at + 1 < len(args) else ()
        wide = args_[0].lstrip("{ ")[:1] in "qv"
        op.slots = max(1, len(values)) if wide else 1
        if op.mem.does == "r":
            op.kind, op.lat, op.defs, op.uses = "load", "load", values, where
        else:
            op.kind, op.lat, op.uses = "store", "zero", values + where
        return op
    is_fp = lambda a: bool(re.match(r"[vbhsdq]\d", a))  # noqa: E731
    to_fp = bool(args_) and is_fp(args_[0]) or base.startswith(("fcmp", "fccmp"))
    from_fp = any(is_fp(a) for a in args_)
    op.defs, op.uses = first, others
    if base in ("cmp", "cmn", "tst", "ccmp", "ccmn", "fcmp", "fcmpe", "fccmp"):
        op.defs, op.uses = ("flags",), first + others + (("flags",) if "ccm" in base else ())
    elif base in ("subs", "adds", "ands", "bics", "negs", "adcs", "sbcs"):
        op.defs = first + ("flags",)
    if base.startswith(("csel", "cinc", "cset", "csinc", "csinv", "csneg", "cinv", "cneg", "fcsel", "adc", "sbc")):
        op.uses += ("flags",)
    if base in ("movk", "bfi", "bfxil", "ins", "mla", "mls", "fmla", "fmls", "bsl", "bit", "bif", "sdot", "udot", "usdot") \
            or re.search(r"(mlal2?|mlsl2?|aba|abal2?|adalp|sra)$", base) or base == "mov" and args_[0].endswith("]") \
            or re.fullmatch(r"(xtn|sqxtn|uqxtn|sqxtun|fcvtn|shrn|rshrn)2", base):
        op.uses += first
    if to_fp or from_fp:
        op.kind, op.lat = "fp", "vint"
        shape = re.search(r"\.(\d*)([bhsd])", args_[0])
        letter = shape[2] if shape else args_[0][0] if args_[0][0] in "bhsd" else "s"
        whole = lambda a: bool(re.match(r"[wx]\d|[wx]zr", a))  # noqa: E731
        if base.startswith(("fdiv", "fsqrt")):
            op.kind = "fdiv"
            op.lat = "fsqrt" if base.startswith("fsqrt") else "fdiv64" if letter == "d" else "fdiv32"
        elif re.match(r"fn?m(add|sub)|fml[as]", base):
            op.lat = "fma"
        elif re.match(r"fn?mul|(s|u|sqd|sqrd|p)?mul|ml[as]|[su]ml[as]l|(us|s|u)dot|[su]mull", base):
            op.lat = "fmul" if base[0] == "f" else "mul"
        elif base.startswith(("fadd", "fsub", "fabd")):
            op.lat = "fadd"
        elif base.startswith(("scvtf", "ucvtf", "fcvt", "frint")):
            op.lat, op.extra = "mul", 3 if whole(args_[0]) or whole(args_[-1]) else 0
        elif base in ("fmov", "umov", "smov", "mov", "dup", "ins") and any(map(whole, args_)):
            op.lat = "mul"
        elif base in ("fmov", "movi", "mvni") and not others or base == "mov" and len(args_) == 2 and "[" not in rest:
            op.lat = "zero"                                 # a constant: a unit, and no wait for it
            if base == "mov" or base == "movi" and re.search(r"#(0x)?0+$", rest):
                op.kind = "none"                            # a whole copy or a zero never reaches a unit: sixteen a turn take 2.0 cycles on an M3, sixteen fadd 4.0
    elif base in ("sdiv", "udiv"):
        op.kind = op.lat = "sdiv"
    elif re.fullmatch(r"mul|madd|msub|mneg|[su]mull|[su]mulh|[su]m(add|sub|neg)l", base):
        op.lat, op.kind = "mul", "imul"
        if len(each) == 4:
            op.addend = each[3]
    elif base == "mov" and len(args) == 2:
        op.lat, op.kind = "zero", "none"
    else:
        shift = re.search(r"\b(lsl|lsr|asr|ror) #(\d+)$", rest)
        cheap = shift and shift[1] == "lsl" and int(shift[2]) <= 4 and base in ("add", "sub")
        if len(args) >= 4 and shift and int(shift[2]) and not cheap or re.search(r"[su]xt[bhwx]", rest) and len(args) >= 3:
            op.extra = 1
    return op
