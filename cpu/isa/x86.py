"""One x86-64 instruction's bytes, split into the parts they are made of. Checked against LLVM's own length for every form in the atlas."""
from __future__ import annotations

LEGACY = {0x66: "operand size", 0x67: "address size", 0xF0: "lock", 0xF2: "repne", 0xF3: "rep", 0x2E: "cs", 0x36: "ss", 0x3E: "ds", 0x26: "es", 0x64: "fs", 0x65: "gs"}
MAPS = {0: "one-byte", 1: "0F", 2: "0F 38", 3: "0F 3A", 4: "map 4 (APX)", 5: "map 5", 6: "map 6", 7: "map 7", 8: "XOP 8", 9: "XOP 9", 10: "XOP A"}
PP = {0: "none", 1: "66", 2: "F3", 3: "F2"}
# A jump with a 66 prefix is read as LLVM and AMD read it, with a two-byte distance; Intel's chips ignore the prefix there.
# One-byte opcodes with a ModRM byte, and those with an immediate: b one byte, z two or four by operand size, v up to eight.
MODRM1 = {*(x + y for x in range(0, 0x40, 8) for y in range(4)), 0x62, 0x63, 0x69, 0x6B, *range(0x80, 0x90), 0xC0, 0xC1, 0xC4, 0xC5, 0xC6, 0xC7, *range(0xD0, 0xD4), *range(0xD8, 0xE0), 0xF6, 0xF7, 0xFE, 0xFF}
IMM1 = {**{x + 4: "b" for x in range(0, 0x40, 8)}, **{x + 5: "z" for x in range(0, 0x40, 8)}, 0x68: "z", 0x69: "z", 0x6A: "b", 0x6B: "b", **dict.fromkeys(range(0x70, 0x80), "b"), 0x80: "b", 0x81: "z", 0x82: "b", 0x83: "b",
        0xA8: "b", 0xA9: "z", **dict.fromkeys(range(0xB0, 0xB8), "b"), **dict.fromkeys(range(0xB8, 0xC0), "v"), 0xC0: "b", 0xC1: "b", 0xC2: "w", 0xC6: "b", 0xC7: "z", 0xC8: "wb", 0xCA: "w", 0xCD: "b", 0xD4: "b", 0xD5: "b",
        **dict.fromkeys(range(0xE0, 0xE8), "b"), 0xE8: "z", 0xE9: "z", 0xEB: "b", **dict.fromkeys(range(0xA0, 0xA4), "m")}
NOMODRM2 = {5, 6, 7, 8, 9, 0xB, 0xE, *range(0x30, 0x38), 0x77, *range(0x80, 0x90), 0xA0, 0xA1, 0xA2, 0xA8, 0xA9, 0xAA, *range(0xC8, 0xD0)}
IMM2 = {**dict.fromkeys((0x70, 0x71, 0x72, 0x73, 0xA4, 0xAC, 0xBA, 0xC2, 0xC4, 0xC5, 0xC6), "b"), **dict.fromkeys(range(0x80, 0x90), "z")}


def parts(code: bytes) -> dict:
    """{parts: [{name, at, hex, about, fields: [[name, high bit, low bit, value, about]]}], length, map, opcode}. at is the byte's place."""
    out, at = [], 0

    def take(name, n, about="", fields=()):
        nonlocal at
        if at + n > len(code):
            raise ValueError("the bytes end in the middle of an instruction")
        got = code[at:at + n]
        out.append({"name": name, "at": at, "hex": got.hex(), "about": about, "fields": [list(f) for f in fields]})
        at += n
        return got
    bit = lambda v, n: v >> n & 1  # noqa: E731
    pre, rex, w = set(), 0, 0
    while at < len(code) and code[at] in LEGACY:
        pre.add(code[at])
        take("prefix", 1, LEGACY[code[at]])
    if at >= len(code):
        raise ValueError("there is only a prefix")
    b, m, kind, x4 = code[at], 0, "legacy", 0
    if 0x40 <= b <= 0x4F:
        rex, w = b, bit(b, 3)
        take("REX", 1, "64-bit operands and registers 8 to 15", [("0100", 7, 4, 4, "marks a REX prefix"), ("W", 3, 3, w, "64-bit operands"), ("R", 2, 2, bit(b, 2), "extends ModRM.reg"), ("X", 1, 1, bit(b, 1), "extends SIB.index"), ("B", 0, 0, b & 1, "extends ModRM.rm, SIB.base or the opcode's register")])
    elif b == 0xD5:
        if at + 1 >= len(code):
            raise ValueError("the REX2 prefix isn't whole")
        p = code[at + 1]
        kind, m, w = "rex2", bit(p, 7), bit(p, 3)
        take("REX2", 2, "registers 16 to 31 for older instructions (APX)", [("M0", 7, 7, m, "0F map"), ("R4", 6, 6, bit(p, 6), "extends reg"), ("X4", 5, 5, bit(p, 5), "extends index"), ("B4", 4, 4, bit(p, 4), "extends base or rm"), ("W", 3, 3, w, "64-bit operands"), ("R3", 2, 2, bit(p, 2), "extends reg"), ("X3", 1, 1, bit(p, 1), "extends index"), ("B3", 0, 0, p & 1, "extends base or rm")])
    elif b == 0xC5 and at + 1 < len(code):
        p = code[at + 1]
        kind, m = "vex", 1
        take("VEX (2 bytes)", 2, "a vector instruction with up to three operands", [("R", 7, 7, bit(p, 7) ^ 1, "extends reg; stored inverted"), ("vvvv", 6, 3, (p >> 3 & 15) ^ 15, "another register; stored inverted"), ("L", 2, 2, bit(p, 2), "0: 128 bits, 1: 256 bits"), ("pp", 1, 0, p & 3, "stands for prefix " + PP[p & 3])])
    elif (b == 0xC4 or b == 0x8F and at + 1 < len(code) and code[at + 1] & 31 >= 8) and at + 2 < len(code):
        p, q = code[at + 1], code[at + 2]
        kind, m, w = "xop" if b == 0x8F else "vex", p & 31, bit(q, 7)
        take("XOP" if b == 0x8F else "VEX (3 bytes)", 3, "a vector instruction with up to three operands", [("R", 15, 15, bit(p, 7) ^ 1, "extends reg; stored inverted"), ("X", 14, 14, bit(p, 6) ^ 1, "extends index; stored inverted"), ("B", 13, 13, bit(p, 5) ^ 1, "extends base or rm; stored inverted"), ("map", 12, 8, m, "opcode map " + MAPS.get(m, str(m))),
             ("W", 7, 7, w, "operand size, or part of the opcode"), ("vvvv", 6, 3, (q >> 3 & 15) ^ 15, "another register; stored inverted"), ("L", 2, 2, bit(q, 2), "0: 128 bits, 1: 256 bits"), ("pp", 1, 0, q & 3, "stands for prefix " + PP[q & 3])])
    elif b == 0x62 and at + 3 < len(code):
        p, q, r = code[at + 1:at + 4]
        kind, m, w = "evex", p & 7, bit(q, 7)
        size = r >> 5 & 3
        take("EVEX", 4, "masking, broadcasting, 512 bits and registers 16 to 31", [("R", 23, 23, bit(p, 7) ^ 1, "extends reg; stored inverted"), ("X", 22, 22, bit(p, 6) ^ 1, "extends index or rm; stored inverted"), ("B", 21, 21, bit(p, 5) ^ 1, "extends base or rm; stored inverted"), ("R'", 20, 20, bit(p, 4) ^ 1, "extends reg to 16 to 31; stored inverted"),
             ("B4", 19, 19, bit(p, 3), "extends base to 16 to 31 (APX)"), ("map", 18, 16, m, "opcode map " + MAPS[m]), ("W", 15, 15, w, "operand size, or part of the opcode"), ("vvvv", 14, 11, (q >> 3 & 15) ^ 15, "another register; stored inverted"), ("U", 10, 10, bit(q, 2), "1, except with 256-bit rounding or APX"), ("pp", 9, 8, q & 3, "stands for prefix " + PP[q & 3]),
             ("z", 7, 7, bit(r, 7), "1: masked-off elements become zero"), ("L'L", 6, 5, size, "0: 128, 1: 256, 2: 512 bits, or the rounding mode"), ("b", 4, 4, bit(r, 4), "broadcast one element, or round as L'L says"), ("V'", 3, 3, bit(r, 3) ^ 1, "extends vvvv to 16 to 31; stored inverted"), ("aaa", 2, 0, r & 7, "mask register k1 to k7; 0 means none")])
    if kind in ("legacy", "rex2"):
        if m or at < len(code) and code[at] == 0x0F and kind == "legacy":
            if not m:
                take("escape", 1, "the opcode is in the 0F map")
                m = 1
            if at < len(code) and code[at] in (0x38, 0x3A) and kind == "legacy":
                m = 2 if code[at] == 0x38 else 3
                take("escape", 1, f"the opcode is in the {MAPS[m]} map")
    op = code[at] if at < len(code) else 0
    if kind == "legacy" and m == 1 and op == 0x0F:                       # 3DNow!: the opcode comes last
        take("opcode", 1, "3DNow!: the last byte says which")
    else:
        take("opcode", 1, f"map {MAPS.get(m, m)}")
    if kind in ("legacy", "rex2"):
        has = op in MODRM1 if m == 0 else op not in NOMODRM2 if m == 1 else True
        imm = IMM1.get(op, "") if m == 0 else IMM2.get(op, "") if m == 1 else "b" if m == 3 else ""
        if m == 1 and op == 0x78 and (0x66 in pre or 0xF2 in pre):
            imm = "bb"
        if kind == "rex2" and m == 0 and op == 0xA1:
            imm = "8"
    else:
        has = not (kind == "vex" and m == 1 and op == 0x77)
        imm = "b" if m == 3 or kind == "vex" and m == 1 and op in IMM2 and op < 0xF0 and op not in range(0x80, 0x90) or kind == "evex" and m == 1 and op in (0x70, 0x71, 0x72, 0x73, 0xC2, 0xC4, 0xC5, 0xC6) or m == 8 else "4" if m == 10 else ""
        if kind == "vex" and m == 7 or kind == "evex" and m == 7:
            imm = "4"
        if kind == "evex" and m == 4:
            imm = IMM1.get(op, "") if op in (0x69, 0x6B, 0x80, 0x81, 0x83, 0xC0, 0xC1) else "b" if op in (0x24, 0x2C) else ""
    wide = 2 if (0x66 in pre or kind == "evex" and m == 4 and code[out[-2]["at"] + 2] & 3 == 1) and not w else 4
    if has:
        if at >= len(code):
            raise ValueError("the ModRM byte is missing")
        mr = code[at]
        mod, reg, rm = mr >> 6, mr >> 3 & 7, mr & 7
        # an opcode group keeps part of its opcode in reg, and only some of F6/F7 take an immediate
        if m == 0 and op in (0xF6, 0xF7) or kind == "evex" and m == 4 and op in (0xF6, 0xF7):
            imm = ("b" if op == 0xF6 else "z") if reg < 2 else ""
        take("ModRM", 1, "which registers, or how the address is made", [("mod", 7, 6, mod, {0: "memory", 1: "memory, with a one-byte displacement", 2: "memory, with a four-byte displacement", 3: "a register"}[mod]), ("reg", 5, 3, reg, "a register, or more of the opcode"), ("rm", 2, 0, rm, "a register" if mod == 3 else "a SIB byte follows" if rm == 4 else "relative to the next instruction" if rm == 5 and not mod else "the base register")])
        never = m == 1 and kind == "legacy" and op in (0x20, 0x21, 0x22, 0x23)
        if mod != 3 and not never:
            base = rm
            if rm == 4:
                sib = code[at] if at < len(code) else 0
                base = sib & 7
                take("SIB", 1, "base + index × scale", [("scale", 7, 6, sib >> 6, f"index × {1 << (sib >> 6)}"), ("index", 5, 3, sib >> 3 & 7, "the index register; 4 means none"), ("base", 2, 0, base, "the base register")])
            if mod == 1:
                take("displacement", 1, "added to the address" + (", times the operand's size (EVEX)" if kind == "evex" else ""))
            elif mod == 2 or mod == 0 and base == 5:
                take("displacement", 4, "added to the address")
    if kind == "legacy" and m == 1 and op == 0x0F:
        take("opcode suffix", 1, "which 3DNow! operation")
    for c in imm:
        n = {"b": 1, "w": 2, "z": wide, "v": 8 if w else wide, "4": 4, "8": 8, "m": 4 if 0x67 in pre else 8}[c]
        take("immediate", n, "a constant, lowest byte first" if n > 1 else "a constant")
    return {"parts": out, "length": at, "kind": kind, "map": m, "opcode": op}
