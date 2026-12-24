"""What each RISC-V instruction does, in our own words. Names are built from parts (vfw + macc + .vf), so most sentences are too.

about(name) gives (sentence, kind), or ("", kind) when no rule knows it: the page then says so rather than guess.
"""
from __future__ import annotations

import re

SIZE = {"b": "8-bit", "h": "16-bit", "w": "32-bit", "d": "64-bit", "q": "128-bit"}
FP = {"s": "single-precision", "d": "double-precision", "h": "half-precision", "q": "quad-precision", "bf16": "BF16"}
INT = {"w": "a signed 32-bit integer", "wu": "an unsigned 32-bit integer", "l": "a signed 64-bit integer", "lu": "an unsigned 64-bit integer"}
CMP = {"eq": "equal", "ne": "not equal", "lt": "less than", "ltu": "less than, unsigned", "le": "less than or equal", "leu": "less than or equal, unsigned", "gt": "greater than", "gtu": "greater than, unsigned", "ge": "greater than or equal", "geu": "greater than or equal, unsigned"}
PLAIN = {
    "add": ("Adds two registers.", "add and subtract"), "addi": ("Adds a small constant to a register.", "add and subtract"), "sub": ("Subtracts one register from another.", "add and subtract"),
    "and": ("ANDs two registers.", "logic"), "andi": ("ANDs a register with a small constant.", "logic"), "or": ("ORs two registers.", "logic"), "ori": ("ORs a register with a small constant.", "logic"),
    "xor": ("XORs two registers.", "logic"), "xori": ("XORs a register with a small constant.", "logic"), "andn": ("ANDs one register with the inverse of another.", "logic"), "orn": ("ORs one register with the inverse of another.", "logic"),
    "xnor": ("XORs two registers and inverts the result.", "logic"), "sll": ("Shifts left by a register.", "shift"), "slli": ("Shifts left by a constant.", "shift"), "srl": ("Shifts right by a register, filling with zeros.", "shift"),
    "srli": ("Shifts right by a constant, filling with zeros.", "shift"), "sra": ("Shifts right by a register, copying the sign.", "shift"), "srai": ("Shifts right by a constant, copying the sign.", "shift"),
    "rol": ("Rotates left by a register.", "shift"), "ror": ("Rotates right by a register.", "shift"), "rori": ("Rotates right by a constant.", "shift"),
    "slt": ("Gives 1 if one register is less than another, else 0.", "compare"), "slti": ("Gives 1 if a register is less than a constant, else 0.", "compare"),
    "sltu": ("Gives 1 if one register is less than another, unsigned, else 0.", "compare"), "sltiu": ("Gives 1 if a register is less than a constant, unsigned, else 0.", "compare"),
    "lui": ("Puts a 20-bit constant in the upper part of a register.", "move"), "auipc": ("Adds a 20-bit upper constant to the address of this instruction.", "add and subtract"),
    "mul": ("Multiplies, and keeps the lower half.", "multiply"), "mulh": ("Multiplies signed numbers, and keeps the upper half.", "multiply"), "mulhu": ("Multiplies unsigned numbers, and keeps the upper half.", "multiply"),
    "mulhsu": ("Multiplies a signed by an unsigned number, and keeps the upper half.", "multiply"), "div": ("Divides signed numbers. Dividing by 0 gives -1 and doesn't trap.", "divide and square root"),
    "divu": ("Divides unsigned numbers. Dividing by 0 gives all ones and doesn't trap.", "divide and square root"), "rem": ("The remainder of a signed division.", "divide and square root"), "remu": ("The remainder of an unsigned division.", "divide and square root"),
    "clz": ("Counts the zeros above the highest set bit.", "count bits"), "ctz": ("Counts the zeros below the lowest set bit.", "count bits"), "cpop": ("Counts the set bits.", "count bits"),
    "max": ("Keeps the larger signed number.", "min and max"), "maxu": ("Keeps the larger unsigned number.", "min and max"), "min": ("Keeps the smaller signed number.", "min and max"), "minu": ("Keeps the smaller unsigned number.", "min and max"),
    "bset": ("Sets the bit a register names.", "logic"), "bseti": ("Sets one bit.", "logic"), "bclr": ("Clears the bit a register names.", "logic"), "bclri": ("Clears one bit.", "logic"),
    "binv": ("Flips the bit a register names.", "logic"), "binvi": ("Flips one bit.", "logic"), "bext": ("Gives the bit a register names, as 0 or 1.", "logic"), "bexti": ("Gives one bit, as 0 or 1.", "logic"),
    "rev8": ("Reverses the order of the bytes.", "rearrange"), "brev8": ("Reverses the bits within each byte.", "rearrange"), "orc.b": ("Turns each byte that isn't zero into all ones.", "logic"),
    "pack": ("Joins the lower halves of two registers.", "rearrange"), "packh": ("Joins the lowest bytes of two registers.", "rearrange"), "packw": ("Joins the lowest 16 bits of two registers, and sign-extends the 32-bit result.", "rearrange"),
    "xperm4": ("Looks up 4-bit pieces of one register by the 4-bit indexes in another.", "rearrange"), "xperm8": ("Looks up bytes of one register by the byte indexes in another.", "rearrange"),
    "clmul": ("Multiplies without carries, and keeps the lower half.", "crypto"), "clmulh": ("Multiplies without carries, and keeps the upper half.", "crypto"), "clmulr": ("Multiplies without carries, bits reversed.", "crypto"),
    "czero.eqz": ("Gives 0 if the condition register is zero, else the other register.", "move"), "czero.nez": ("Gives 0 if the condition register isn't zero, else the other register.", "move"),
    "sext.b": ("Sign-extends a byte.", "convert"), "sext.h": ("Sign-extends 16 bits.", "convert"), "zext.h": ("Zero-extends 16 bits.", "convert"), "zext.b": ("Zero-extends a byte.", "convert"), "zext.w": ("Zero-extends 32 bits.", "convert"),
    "jal": ("Jumps to a nearby address and keeps the return address.", "branch"), "jalr": ("Jumps to an address in a register and keeps the return address.", "branch"), "j": ("Jumps to a nearby address.", "branch"), "jr": ("Jumps to an address in a register.", "branch"),
    "beqz": ("Branches if a register is zero.", "branch"), "bnez": ("Branches if a register isn't zero.", "branch"), "li": ("Puts a small constant in a register.", "move"), "mv": ("Copies a register.", "move"), "not": ("Inverts every bit.", "logic"), "nop": ("Does nothing.", "other"),
    "addi16sp": ("Moves the stack pointer by a multiple of 16.", "add and subtract"), "addi4spn": ("Adds a multiple of 4 to the stack pointer.", "add and subtract"),
    "fence": ("Keeps earlier and later memory accesses in order, by the kinds named.", "system"), "fence.i": ("Makes later instruction fetches see earlier stores.", "system"), "fence.tso": ("Orders memory accesses as x86 does: only a later load may pass an earlier store.", "system"),
    "ecall": ("Calls the operating system or firmware.", "system"), "ebreak": ("Stops for a debugger.", "system"), "unimp": ("Always traps: the bits are no valid instruction.", "system"), "wfi": ("Waits for an interrupt.", "system"),
    "wrs.nto": ("Waits until the reserved memory may have changed.", "atomic"), "wrs.sto": ("Waits a short while for the reserved memory to change.", "atomic"),
    "mret": ("Returns from a machine-mode trap.", "system"), "sret": ("Returns from a supervisor-mode trap.", "system"), "mnret": ("Returns from an interrupt that can't be masked.", "system"), "dret": ("Leaves debug mode.", "system"),
    "csrrw": ("Reads a control register and writes a new value to it.", "system"), "csrrwi": ("Reads a control register and writes a small constant to it.", "system"), "csrrs": ("Reads a control register and sets bits in it.", "system"),
    "csrrsi": ("Reads a control register and sets some of its lowest five bits.", "system"), "csrrc": ("Reads a control register and clears bits in it.", "system"), "csrrci": ("Reads a control register and clears some of its lowest five bits.", "system"),
    "cbo.clean": ("Writes a changed cache block back to memory.", "system"), "cbo.flush": ("Writes a changed cache block back and drops it.", "system"), "cbo.inval": ("Drops a cache block.", "system"), "cbo.zero": ("Fills a cache block with zeros.", "store"),
    "prefetch.i": ("Hints that an address will soon be run.", "load"), "prefetch.r": ("Hints that an address will soon be read.", "load"), "prefetch.w": ("Hints that an address will soon be written.", "load"),
    "sspush": ("Pushes the return address on the shadow stack.", "system"), "sspopchk": ("Pops the shadow stack and traps if it isn't the return address.", "system"), "ssrdp": ("Reads the shadow stack pointer.", "system"), "sctrclr": ("Clears the record of recent jumps.", "system"),
    "vsetvli": ("Sets how many elements the next vector instructions work on, their size and how registers are grouped.", "vector settings"), "vsetivli": ("As vsetvli, with a constant number of elements.", "vector settings"),
    "vsetvl": ("As vsetvli, with the element size and grouping from a register.", "vector settings"), "fcvtmod.w.d": ("Converts a double to a 32-bit integer modulo 2^32, as JavaScript does.", "convert"),
    "fmvh.x.q": ("Copies the upper half of a quad-precision register to an integer register.", "move"), "fmvp.q.x": ("Makes a quad-precision number from two integer registers.", "move"),
}
VEC = {      # after the leading v, without the operand kinds
    "add": ("Adds elements.", 0), "sub": ("Subtracts elements.", 0), "rsub": ("Subtracts elements from a scalar.", 0), "adc": ("Adds elements and a carry from the mask.", 0), "sbc": ("Subtracts elements and a borrow from the mask.", 0),
    "madc": ("Gives a mask of the carries of an addition.", 0), "msbc": ("Gives a mask of the borrows of a subtraction.", 0), "and": ("ANDs elements.", "logic"), "or": ("ORs elements.", "logic"), "xor": ("XORs elements.", "logic"),
    "andn": ("ANDs elements with the inverse of the other input.", "logic"), "sll": ("Shifts elements left.", "shift"), "srl": ("Shifts elements right, filling with zeros.", "shift"), "sra": ("Shifts elements right, copying the sign.", "shift"),
    "nsrl": ("Shifts right, filling with zeros, and keeps the lower half of each element.", "shift"), "nsra": ("Shifts right, copying the sign, and keeps the lower half of each element.", "shift"), "wsll": ("Zero-extends elements to twice the size and shifts them left.", "shift"),
    "ssrl": ("Shifts right with rounding, filling with zeros.", "shift"), "ssra": ("Shifts right with rounding, copying the sign.", "shift"), "nclip": ("Shifts right with rounding and narrows to half the size, held to the signed range.", "convert"),
    "nclipu": ("Shifts right with rounding and narrows to half the size, held to the unsigned range.", "convert"), "rol": ("Rotates elements left.", "shift"), "ror": ("Rotates elements right.", "shift"),
    "mul": ("Multiplies elements, and keeps the lower half.", "multiply"), "mulh": ("Multiplies signed elements, and keeps the upper half.", "multiply"), "mulhu": ("Multiplies unsigned elements, and keeps the upper half.", "multiply"), "mulhsu": ("Multiplies signed by unsigned elements, and keeps the upper half.", "multiply"),
    "smul": ("Multiplies fixed-point elements with rounding, held to the range.", "multiply"), "div": ("Divides signed elements.", "divide and square root"), "divu": ("Divides unsigned elements.", "divide and square root"), "rem": ("The remainder of signed divisions.", "divide and square root"), "remu": ("The remainder of unsigned divisions.", "divide and square root"),
    "macc": ("Multiplies two inputs and adds the product to the destination.", "multiply and add"), "nmsac": ("Multiplies two inputs and subtracts the product from the destination.", "multiply and add"),
    "madd": ("Multiplies the destination by one input and adds the other.", "multiply and add"), "nmsub": ("Multiplies the destination by one input and subtracts the product from the other.", "multiply and add"),
    "sadd": ("Adds signed elements, held to the range.", 0), "saddu": ("Adds unsigned elements, held to the range.", 0), "ssub": ("Subtracts signed elements, held to the range.", 0), "ssubu": ("Subtracts unsigned elements, held to the range.", 0),
    "aadd": ("Averages signed elements, with rounding.", 0), "aaddu": ("Averages unsigned elements, with rounding.", 0), "asub": ("Halves the difference of signed elements, with rounding.", 0), "asubu": ("Halves the difference of unsigned elements, with rounding.", 0),
    "min": ("Keeps the smaller signed elements.", "min and max"), "minu": ("Keeps the smaller unsigned elements.", "min and max"), "max": ("Keeps the larger signed elements.", "min and max"), "maxu": ("Keeps the larger unsigned elements.", "min and max"),
    "merge": ("Takes each element from one input or the other, by the mask.", "move"), "mv.v": ("Copies a vector, or fills one with a scalar.", "move"), "mv.x.s": ("Copies the first element to an integer register.", "move"), "mv.s.x": ("Copies an integer register to the first element.", "move"),
    "slideup": ("Moves elements up by a number of places.", "rearrange"), "slidedown": ("Moves elements down by a number of places.", "rearrange"), "slide1up": ("Moves elements up one place and puts a scalar in the first.", "rearrange"), "slide1down": ("Moves elements down one place and puts a scalar in the last.", "rearrange"),
    "rgather": ("Picks elements by the indexes in another vector.", "rearrange"), "rgatherei16": ("Picks elements by 16-bit indexes in another vector.", "rearrange"), "compress": ("Packs the elements the mask picks next to each other.", "rearrange"),
    "id.v": ("Numbers the elements: 0, 1, 2 and so on.", "move"), "iota.m": ("Gives each element the count of mask bits set before it.", "mask"), "cpop.m": ("Counts the set bits of a mask.", "mask"), "first.m": ("Finds the first set bit of a mask, or gives -1.", "mask"),
    "msbf.m": ("Sets the mask bits before the first set one.", "mask"), "msif.m": ("Sets the mask bits up to and including the first set one.", "mask"), "msof.m": ("Keeps only the first set bit of a mask.", "mask"),
    "brev8.v": ("Reverses the bits within each byte.", "rearrange"), "brev.v": ("Reverses the bits of each element.", "rearrange"), "rev8.v": ("Reverses the bytes of each element.", "rearrange"), "clz.v": ("Counts the zeros above each element's highest set bit.", "count bits"),
    "ctz.v": ("Counts the zeros below each element's lowest set bit.", "count bits"), "cpop.v": ("Counts the set bits of each element.", "count bits"), "clmul": ("Multiplies 64-bit elements without carries, and keeps the lower half.", "crypto"), "clmulh": ("Multiplies 64-bit elements without carries, and keeps the upper half.", "crypto"),
}
VFP = {
    "add": ("Adds floats.", "add and subtract"), "sub": ("Subtracts floats.", "add and subtract"), "rsub": ("Subtracts floats from a scalar.", "add and subtract"), "mul": ("Multiplies floats.", "multiply"), "div": ("Divides floats.", "divide and square root"), "rdiv": ("Divides a scalar by floats.", "divide and square root"),
    "sqrt.v": ("Square roots of floats.", "divide and square root"), "rsqrt7.v": ("Estimates 1/√x to 7 bits.", "estimate"), "rec7.v": ("Estimates 1/x to 7 bits.", "estimate"), "min": ("Keeps the smaller floats.", "min and max"), "max": ("Keeps the larger floats.", "min and max"),
    "sgnj": ("Takes the sign from the other input.", "logic"), "sgnjn": ("Takes the inverse of the other input's sign.", "logic"), "sgnjx": ("XORs the signs.", "logic"), "class.v": ("Says what kind of number each float is: zero, infinity, NaN and so on.", "compare"),
    "merge": ("Takes each float from a vector or a scalar, by the mask.", "move"), "mv.v": ("Fills a vector with a float.", "move"), "mv.f.s": ("Copies the first element to a float register.", "move"), "mv.s.f": ("Copies a float register to the first element.", "move"),
    "slide1up": ("Moves floats up one place and puts a scalar in the first.", "rearrange"), "slide1down": ("Moves floats down one place and puts a scalar in the last.", "rearrange"),
}
FMA = {"macc": "vd = a × b + vd", "nmacc": "vd = -(a × b) - vd", "msac": "vd = a × b - vd", "nmsac": "vd = -(a × b) + vd", "madd": "vd = vd × a + b", "nmadd": "vd = -(vd × a) - b", "msub": "vd = vd × a - b", "nmsub": "vd = -(vd × a) + b"}
RED = {"sum": "Adds up all elements", "and": "ANDs all elements together", "or": "ORs all elements together", "xor": "XORs all elements together", "max": "Finds the largest signed element", "maxu": "Finds the largest unsigned element", "min": "Finds the smallest signed element", "minu": "Finds the smallest unsigned element"}
AMO = {"add": "Adds a register to memory", "and": "ANDs a register into memory", "or": "ORs a register into memory", "xor": "XORs a register into memory", "swap": "Swaps a register with memory", "max": "Keeps the larger signed number in memory", "maxu": "Keeps the larger unsigned number in memory",
       "min": "Keeps the smaller signed number in memory", "minu": "Keeps the smaller unsigned number in memory", "cas": "Writes a new value to memory if the old one is the one expected"}
ORDER = {"": "", ".aq": " Later memory accesses stay after it (acquire).", ".rl": " Earlier memory accesses stay before it (release).", ".aqrl": " No memory access moves across it (acquire and release)."}
CRYPTO = {"aes": "AES", "sha256": "SHA-256", "sha512": "SHA-512", "sm3": "SM3, China's hash", "sm4": "SM4, China's block cipher"}


def about(name):
    """(what it does, its kind) of a mnemonic without its operand kinds."""
    n = name
    if n.startswith("c.") and n != "c.mop":
        say, kind = about({"lwsp": "lw", "ldsp": "ld", "swsp": "sw", "sdsp": "sd", "fldsp": "fld", "fsdsp": "fsd"}.get(n[2:], n[2:]))
        return (say and say + (" From the stack." if n.endswith("sp") and n[2] in "l" or n == "c.fldsp" else " To the stack." if n in ("c.swsp", "c.sdsp", "c.fsdsp") else "") + " Two bytes instead of four."), kind
    if n in PLAIN:
        return PLAIN[n]
    if (n[:-1] in PLAIN) and n.endswith("w") and n[0] not in "fv":
        say, kind = PLAIN[n[:-1]]
        return say[:-1] + ", in the lower 32 bits. The result is sign-extended.", kind
    if n in ("add.uw", "slli.uw"):
        return ("Adds a register to another's lower 32 bits, zero-extended." if n[0] == "a" else "Zero-extends the lower 32 bits and shifts them left."), "add and subtract" if n[0] == "a" else "shift"
    if m := re.fullmatch(r"sh([123])add(\.uw)?", n):
        return f"Shifts one register{chr(39) + 's lower 32 bits' if m[2] else ''} left by {m[1]} and adds another: an address in an array of {2 ** int(m[1])}-byte elements.", "add and subtract"
    if m := re.fullmatch(r"b(eq|ne|lt|ltu|ge|geu)", n):
        return f"Branches if the first register is {CMP[m[1]]}{'' if m[1] in ('eq', 'ne') else ''} to the second.".replace("less than to", "less than").replace("less than, unsigned to the second", "less than the second, unsigned").replace("equal, unsigned to the second", "equal to the second, unsigned"), "branch"
    if m := re.fullmatch(r"l([bhwd])(u?)((?:\.aq(?:rl)?)?)", n):
        return f"Loads {SIZE[m[1]]} data" + (", zero-extended." if m[2] else "." if m[1] == "d" else ", sign-extended.") + ORDER[m[3]], "load"
    if m := re.fullmatch(r"s([bhwd])((?:\.(?:aq)?rl)?)", n):
        return f"Stores {SIZE[m[1]]} data." + ORDER[m[2]], "store"
    if m := re.fullmatch(r"f([ls])([hwdq])", n):
        return f"{'Loads' if m[1] == 'l' else 'Stores'} a {FP[{'w': 's'}.get(m[2], m[2])]} float.", "load" if m[1] == "l" else "store"
    if m := re.fullmatch(r"(lr|sc)\.([wd])(.*)", n):
        return ("Loads memory and reserves it, for a store that only works if nobody else wrote." if m[1] == "lr" else "Stores if the reservation still holds, and says whether it did.") + ORDER[m[3]], "atomic"
    if m := re.fullmatch(r"amo([a-z]+)\.([bhwdq])(.*)", n):
        return f"{AMO[m[1]]}, {SIZE[m[2]]}, in one step, and gives the old value.{ORDER[m[3]]}", "atomic"
    if re.match(r"(c\.)?mop\b", n) or n == "mop":
        return "Gives 0, or does nothing, until a later extension gives these bits a meaning.", "other"
    if re.match(r"(hl|hs)vx?\.", n):
        return ("Loads" if n[1] == "l" else "Stores") + " a guest's memory from the hypervisor.", "system"
    if re.match(r"(h?s?fence|h?s?inval|hf|hinval|sinval)\.", n):
        return ("Drops cached address translations." if "fence.v" in n or "inval.v" in n or "gvma" in n else "Orders address-translation changes."), "system"
    for k, what in CRYPTO.items():
        if n.startswith(k) or n.startswith("v" + (k[:4] if k.startswith("sha") else k)):
            what = "SHA-2" if n.startswith("vsha") else what
            return f"One step of {what}.", "crypto"
    if n in ("vghsh", "vgmul"):
        return "Multiplies in the field that AES-GCM uses" + (", after XORing in the next block." if n == "vghsh" else "."), "crypto"
    return vector(n) if n.startswith("v") else scalar_fp(n) if n.startswith("f") else ("", "other")


def scalar_fp(n):
    if m := re.fullmatch(r"fn?m(add|sub)\.(\w+)", n):
        return f"{'-(' if n[1] == 'n' else ''}a × b{')' if n[1] == 'n' else ''} {'-' if (m[1] == 'sub') != (n[1] == 'n') else '+'} c on {FP[m[2]]} floats, rounded once.", "multiply and add"
    if m := re.fullmatch(r"fcvt\.(\w+)\.(\w+)", n):
        a, b = m[1], m[2]
        name = lambda x: INT.get(x) or f"a {FP[x]} float"  # noqa: E731
        return f"Converts {name(b)} to {name(a)}.", "convert"
    if m := re.fullmatch(r"fmv\.(\w)\.(\w)", n):
        return f"Copies bits from {'an integer' if m[2] == 'x' else 'a float'} register to {'an integer' if m[1] == 'x' else 'a float'} register, unchanged.", "move"
    m = re.fullmatch(r"f(\w+)\.(s|d|h|q)", n)
    one = {"add": ("Adds two", "add and subtract"), "sub": ("Subtracts two", "add and subtract"), "mul": ("Multiplies two", "multiply"), "div": ("Divides two", "divide and square root"), "min": ("Keeps the smaller of two", "min and max"), "max": ("Keeps the larger of two", "min and max"),
           "minm": ("Keeps the smaller of two, or NaN if either is one:", "min and max"), "maxm": ("Keeps the larger of two, or NaN if either is one:", "min and max"), "sgnj": ("Takes the other input's sign, on", "logic"), "sgnjn": ("Takes the inverse of the other input's sign, on", "logic"), "sgnjx": ("XORs the signs of two", "logic")}
    if not m:
        return "", "other"
    op, fp = m[1], FP[m[2]]
    if op in one:
        return f"{one[op][0]} {fp} floats.", one[op][1]
    if op == "sqrt":
        return f"The square root of a {fp} float.", "divide and square root"
    if op == "class":
        return f"Says what kind of number a {fp} float is: zero, infinity, NaN and so on.", "compare"
    if op == "li":
        return f"Puts one of 32 common {fp} constants in a register.", "move"
    if op in ("round", "roundnx"):
        return f"Rounds a {fp} float to a whole number, kept as a float.", "round"
    if q := re.fullmatch(r"(eq|lt|le)(q?)", op):
        return f"Gives 1 if one {fp} float is {CMP[q[1]]}{' to' if q[1] != 'lt' else ''} another, else 0{', and raises no flag for a quiet NaN' if q[2] else ''}.", "compare"
    return "", "other"


def vector(n):
    v = n[1:]
    if v in VEC:
        return VEC[v][0], VEC[v][1] or "add and subtract"
    if m := re.fullmatch(r"([ls])(?:(\d)r(?:e(\d+))?|m)\.v", v):
        return f"{'Loads' if m[1] == 'l' else 'Stores'} " + (f"{m[2]} whole register{'s' * (m[2] != '1')}, whatever the settings say." if m[2] else "a mask."), "load" if m[1] == "l" else "store"
    if m := re.fullmatch(r"mv(\d)r\.v", v):
        return f"Copies {m[1]} whole register{'s' * (m[1] != '1')}, whatever the settings say.", "move"
    if m := re.fullmatch(r"([ls])(s|ux|ox)?(?:seg(\d))?e(i?)(\d+)(ff)?\.v", v):
        verb, seg = "Loads" if m[1] == "l" else "Stores", m[3]
        what = f"records of {seg} fields, one register for each field" if seg else "elements"
        how = {"s": ", a fixed distance apart", "ux": f", at {m[5]}-bit offsets from a vector, in any order", "ox": f", at {m[5]}-bit offsets from a vector, in order", None: ", side by side"}[m[2]]
        size = "" if m[4] else f"{m[5]}-bit "
        return f"{verb} {size if not seg else ''}{what}{' of ' + m[5] + ' bits' if seg and not m[4] else ''}{how}.{' It stops without a trap if a later element can not be read.' if m[6] else ''}".replace("can not", "can't"), "load" if m[1] == "l" else "store"
    if m := re.fullmatch(r"([sz])ext\.vf(\d)", v):
        return f"{'Sign' if m[1] == 's' else 'Zero'}-extends elements to {m[2]} times their size.", "convert"
    if m := re.fullmatch(r"m(and|nand|andn|xor|or|nor|orn|xnor)", v):
        return f"{ {'and': 'ANDs', 'nand': 'NANDs', 'andn': 'ANDs one with the inverse of the other,', 'xor': 'XORs', 'or': 'ORs', 'nor': 'NORs', 'orn': 'ORs one with the inverse of the other,', 'xnor': 'XNORs'}[m[1]]} two masks.", "mask"
    if m := re.fullmatch(r"m([sf])(\w+)", v):
        if m[2] in CMP:
            return f"Gives a mask of the {'floats' if m[1] == 'f' else 'elements'} that are {CMP[m[2]]}{' to' if m[2] in ('eq', 'le', 'ge') else ''}{' the other input' if ',' not in CMP[m[2]] else ''}.", "compare"
    if m := re.fullmatch(r"(f?)(w?)red([ou]?)(\w+)", v):
        kind = m[4]
        order = m[3] if m[1] else ""
        kind = kind if m[1] else m[3] + kind
        if kind in RED:
            signed = RED[kind] if not m[1] else RED[kind].replace("signed element", "float").replace("elements", "floats")
            return f"{signed}, with a starting value{', into twice the size' if m[2] else ''}{', strictly in order' if order == 'o' else ', in any order' if order == 'u' else ''}.", "add across"
    if v == "wredsumu":
        return "Adds up all unsigned elements, with a starting value, into twice the size.", "add across"
    if v.startswith("f") and (m := re.fullmatch(r"f([wn]?)cvt(bf16)?\.(?:(rtz|rod)\.)?(\w+)\.(\w+)\.[vw]", v)):
        name = {"f": "BF16" if m[2] else "floats", "x": "signed integers", "xu": "unsigned integers"}
        to, frm = name[m[4]], name[m[5]]
        if m[2]:
            to, frm = ("floats", "BF16") if m[1] == "w" else ("BF16", "floats")
        return f"Converts {frm} to {to}{ {'': '', 'w': ' of twice the size', 'n': ' of half the size'}[m[1]]}{ {None: '', 'rtz': ', rounding toward zero', 'rod': ', rounding so that a second rounding stays right'}[m[3]]}.", "convert"
    if v.startswith("f"):
        w = v.startswith("fw")
        op = v[2:] if w else v[1:]
        op = op.replace("bf16", "")
        if op in FMA:
            return f"{FMA[op]} on floats, rounded once{', into twice the size' if w else ''}.", "multiply and add"
        if op in VFP:
            return (VFP[op][0][:-1] + ", into twice the size." if w else VFP[op][0]), VFP[op][1]
        return "", "other"
    if m := re.fullmatch(r"w(add|sub|mul|macc)(u|su|us)?", v):
        sign = {None: "signed", "u": "unsigned", "su": "signed by unsigned", "us": "unsigned by signed"}[m[2]]
        say = {"add": f"Adds {sign} elements", "sub": f"Subtracts {sign} elements", "mul": f"Multiplies {sign} elements", "macc": f"Multiplies {sign} elements and adds the product to the destination"}[m[1]]
        return say + (", into twice the size." if m[1] != "macc" else ", which has twice the size."), {"mul": "multiply", "macc": "multiply and add"}.get(m[1], "add and subtract")
    return "", "other"
