"""How many operations one ARM instruction does on data, from its words in a listing: (type, scalar or vector, what it does, operations).

What counts: an addition, subtraction, multiplication, division, square root, minimum or maximum of floating-point numbers, or of whole numbers in a vector
register. A fused multiply-add is two. A dot product and a matrix instruction are the multiplications and additions they stand for. What doesn't: moves, shuffles,
conversions, comparisons, absolute values, sign changes, logic and shifts. Whole-number arithmetic in ordinary registers isn't counted either, because most of it finds
addresses and counts turns; `whole_number` tells it apart, so that an answer can say it was there.
"""
from __future__ import annotations

import re

import arm64

FLOAT = {"h": "f16", "s": "f32", "d": "f64"}
WHOLE = {"b": "i8", "h": "i16", "s": "i32", "d": "i64"}
SCALAR = re.compile(r"^(add|sub|adds|subs|mul|madd|msub|mneg|[su]mull|[su]madd[l]|[su]msubl|[su]mulh|[su]div)$")


def whole_number(op):
    """Whole-number arithmetic in ordinary registers."""
    return op.kind in ("int", "imul", "sdiv") and bool(SCALAR.match(op.name))


def _shape(op):
    """(lanes, letter) of the result, however the listing writes it."""
    base, _, arrangement = op.name.partition(".")
    m = re.search(r"^(\d*)([bhsd])$", arrangement) or re.search(r"\.(\d*)([bhsd])", op.args[0] if op.args else "")
    if m:
        lanes = int(m[1]) if m[1] else 1
        if op.args and re.match(r"[bhsd]\d", op.args[0]):       # faddp.2s s0, v1: one result out of a vector
            return 0, m[2], lanes
        return lanes, m[2], lanes
    first = op.args[0] if op.args else ""
    return (0, first[0], 1) if re.match(r"[bhsd]\d", first) else (0, "", 0)


def ops(text):
    """(type, form, how, operations) or None."""
    op = arm64.decode(text)
    if op.kind not in ("fp", "fdiv") or op.mem:
        return None
    base = op.name.partition(".")[0]
    lanes, letter, source = _shape(op)
    if not letter:
        return None
    form, n = ("vector", lanes) if lanes else ("scalar", 1)
    flo, who = FLOAT.get(letter), WHOLE[letter]
    # machine learning's own instructions
    if base.startswith("bfmmla"):
        return "bf16", "vector", "matrix", 8 * lanes
    if base.startswith("bfdot"):
        return "bf16", "vector", "dot", 4 * lanes
    if base.startswith("bfmlal"):
        return "bf16", "vector", "fma", 2 * lanes
    if re.match(r"(us|s|u)mmla$", base):
        return "i8", "vector", "matrix", 16 * lanes
    if re.match(r"(us|su|s|u)dot$", base):
        return "i8", "vector", "dot", 8 * lanes
    if re.match(r"fml[as]l2?$", base):
        return "f16", "vector", "fma", 2 * lanes
    if base.startswith("f"):
        if not flo:
            return None
        if base in ("fmadd", "fmsub", "fnmadd", "fnmsub", "fmla", "fmls", "frecps", "frsqrts", "fcmla"):
            return flo, form, "fma", 2 * n
        if base in ("fdiv", "fsqrt"):
            return flo, form, base[1:], n
        if base in ("fmaxv", "fminv", "fmaxnmv", "fminnmv"):
            return flo, "vector", "add", source - 1
        if base in ("fadd", "fsub", "fmul", "fnmul", "fmulx", "fabd", "fmax", "fmin", "fmaxnm", "fminnm", "fcadd", "faddp", "fmaxp", "fminp", "fmaxnmp", "fminnmp"):
            return flo, form, "add", n
        return None
    if re.match(r"(ml[as]|sqrdml[as]h)$", base):
        return who, form, "fma", 2 * n
    if re.match(r"([su]ml[as]l2?|sqdml[as]l2?|[su]aba|[su]abal2?|[su]adalp)$", base):
        return who, form, "fma", 2 * n
    if base in ("addv", "smaxv", "sminv", "umaxv", "uminv", "saddlv", "uaddlv"):
        return who, "vector", "add", source - 1
    if re.match(r"(add|sub|mul|addp|[su]q?(add|sub)|[su]r?hadd|[su]hsub|[su](add|sub)[lw]2?|[su]addlp|[su]mull2?|sqdmull2?|sqr?dmulh|[su]abdl?2?|[su](max|min)p?)$", base):
        return who, form, "add", n
    return None


def beside(op, text):
    """An instruction that takes a floating-point unit and does no operation: a shuffle, a conversion, a comparison, setting a constant. A whole copy of a
    register and a zero aren't among them: they never reach a unit (cpu/arm64.py; measured on an M3, one copy for each multiply-add slows nothing)."""
    return bool(op.kind == "fp" and not op.mem and not ops(text))
