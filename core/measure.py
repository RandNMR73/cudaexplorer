"""Finds out what is inside this Mac's cores by timing, without admin rights.

    python3 core/measure.py list                      every experiment, what it does and what it has found
    python3 core/measure.py run [NAME...] [--cores PE] [--seconds 50] [--again]     run those that have no answer yet, for so long; the next run goes on
    python3 core/measure.py show NAME                 its curve as text
    python3 core/measure.py write                     put what was found into core/chips/ID.json, beside what others published

The method for a queue is an old one (Henry Wong, 2013; Dougall Johnson and Jiajie Chen used it on Apple's cores): one long chain A, N instructions of one kind, then
a second long chain B that doesn't need the first. While all N fit into the core behind the unfinished A, B starts early and the two overlap. The N at which B has to wait is the size of
whatever those instructions fill. The chains are square roots or divisions and not loads that miss, so nothing outside the core can disturb them.
Answers are kept beside the explorer's other files, so a busy moment costs one experiment and not all.
"""
from __future__ import annotations

import datetime
import json
import os
import re
import statistics
import struct
import subprocess
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
HOME = Path(os.environ.get("KERNEL_EXPLORER_HOME", Path.home() / ".cache/kernel-explorer"))
CORES = {"P": "Performance core", "E": "Efficiency core"}


def sysctl(name):
    return subprocess.run(["/usr/sbin/sysctl", "-n", name], capture_output=True, text=True).stdout.strip()


# ---------------------------------------------------------------- machine code

SAVE = [f"stp x{i}, x{i + 1}, [sp, #-16]!" for i in range(19, 30, 2)] + [f"stp d{i}, d{i + 1}, [sp, #-16]!" for i in range(8, 16, 2)]
LOAD = [f"ldp d{i}, d{i + 1}, [sp], #16" for i in range(14, 7, -2)] + [f"ldp x{i}, x{i + 1}, [sp], #16" for i in range(29, 18, -2)]
START = [*SAVE, "mov x28, x0", "mov x27, x2", *(f"mov x{i}, #1" for i in (*range(3, 18), *range(19, 27))), "mov x8, #0", "sub x26, x2, #1", *(f"fmov v{i}.2d, #1.0" for i in range(32)), "sub sp, sp, #64"]
END = ["add sp, sp, #64", *LOAD, "ret"]
WORDS = {}                              # text of a snippet: its machine code as hex


def lines(text):
    return [y for x in re.split(r"[;\n]", text) if (y := x.strip())]


def assemble(texts):
    """Machine code for each snippet that hasn't any yet. A snippet may hold local labels (1: … 1b)."""
    todo = [t for t in dict.fromkeys(texts) if t not in WORDS]
    if not todo:
        return
    with tempfile.TemporaryDirectory(prefix="core-") as tmp:
        Path(tmp, "a.s").write_text(".text\n" + "".join("\n".join(lines(t)) + "\n.long 0xdeadbeef\n" for t in todo))
        r = subprocess.run(["clang", "-march=armv8.6-a+crypto+sha3+aes+sha2", "-c", "a.s", "-o", "a.o"], cwd=tmp, capture_output=True, text=True)
        if r.returncode:
            raise SystemExit(r.stderr[:800])
        data = Path(tmp, "a.o").read_bytes()
    at = 32
    for _ in range(struct.unpack_from("<I", data, 16)[0]):                       # Mach-O load commands, to the one segment and its first section
        cmd, size = struct.unpack_from("<II", data, at)
        if cmd == 0x19:
            length, offset = struct.unpack_from("<QI", data, at + 72 + 40)
            break
        at += size
    words, one = struct.unpack_from(f"<{length // 4}I", data, offset), []
    done = iter(todo)
    for w in words:
        if w == 0xdeadbeef:
            WORDS[next(done)] = "".join(f"{x:08x}" for x in one)
            one = []
        else:
            one.append(w)


def jump(frm, to):
    return f"{0x14000000 | ((to - frm) // 4 & 0x3ffffff):08x}"


def straight(body, setup="", memory=16384, kind=0, arg=0, each=1):
    """A loop of [(times, snippet)] in a row."""
    return {"body": body, "setup": setup, "memory": memory, "kind": kind, "arg": arg, "each": each}


def placed(chunks, last, memory=16384, each=1, setup=""):
    """Code at places of its own: [(offset, times, hex or snippet)]; execution starts at offset 0 and must come to `last`, where the loop's end stands."""
    return {"chunks": chunks, "last": last, "memory": memory, "kind": 0, "arg": 0, "each": each, "setup": setup}


def snippets(case):
    yield "\n".join([*START, *lines(case["setup"])])
    yield "\n".join(END)
    yield "sub x28, x28, #1"
    for _, s in case.get("body", ()):
        yield s
    for _, _, s in case.get("chunks", ()):
        if not s.startswith("0x"):
            yield s


def emit(name, case, out):
    out.write(f"case {name} {case['memory']} {case['kind']} {case['arg']}\n")
    top = WORDS["\n".join([*START, *lines(case["setup"])])]
    out.write(f"code 0 1 {top}\n")
    at = len(top) // 2
    if "chunks" in case:                                    # the code begins on a page of its own
        base = (at + 4 + 16383) & ~16383
        out.write(f"code {at} 1 {jump(at, base)}\n")
        for where, times, s in case["chunks"]:
            out.write(f"code {base + where} {times} {s[2:] if s.startswith('0x') else WORDS[s]}\n")
        start, at = base, base + case["last"]
    else:
        base = (at + 63) & ~63
        out.write(f"code {at} {(base - at) // 4} d503201f\n" if base > at else "")
        start = at = base
        for times, s in case["body"]:
            if times:
                out.write(f"code {at} {times} {WORDS[s]}\n")
                at += len(WORDS[s]) // 2 * times
    end = WORDS["sub x28, x28, #1"] + f"{0xB4000000 | 2 << 5 | 28:08x}" + jump(at + 8, start) + WORDS["\n".join(END)]
    out.write(f"code {at} 1 {end}\n")


def run(cases, core, rounds=5, samples=5, cycles=150_000, patience=170):
    """{name: {"cycles", "low", "high"}}, cycles of a pass divided by `each`. Others can only add time, so a round counts by its quickest quarter and the answer is the lowest that two rounds agree on."""
    assemble([s for c in cases.values() for s in snippets(c)])
    HOME.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="core-") as tmp:
        exe, src = HOME / "core-probe", HERE / "probe.c"
        if not exe.exists() or exe.stat().st_mtime < src.stat().st_mtime:
            subprocess.run(["clang", "-O2", "-o", str(exe), str(src)], check=True)
        with open(Path(tmp, "cases"), "w") as f:
            for name, c in cases.items():
                emit(name, c, f)
        try:
            r = subprocess.run([str(exe), core, str(rounds), str(samples), str(cycles), str(Path(tmp, "cases"))], capture_output=True, text=True, timeout=patience)
        except subprocess.TimeoutExpired:
            return {}
    got, out = {}, {}
    for x in r.stdout.splitlines():
        name, rnd, v = x.split()
        if rnd == "signal":
            print(f"  {name} crashed: signal {v}", file=sys.stderr)
        else:
            got.setdefault(name, {}).setdefault(int(rnd), []).append(float(v))
    for name, rs in got.items():
        each = cases[name]["each"]
        rows = sorted(sorted(v)[len(v) // 4] / each for v in rs.values())
        near = [v for v in rows if v <= rows[0] * 1.03 + 0.02 / each]
        out[name] = {"cycles": near[len(near) // 2], "low": rows[0], "high": statistics.median(rows), "agree": len(near), "of": len(rows)}
    return out


# ---------------------------------------------------------------- the experiments

EXPERIMENTS = {}


def experiment(name, title, **more):
    """`make(x)` gives one case. xs: what to sweep, {core: [...]} or one list for both. find: how the number is read off the curve."""
    def add(make):
        EXPERIMENTS[name] = {"name": name, "title": title, "make": make, "xs": more.pop("xs", None), "find": more.pop("find", None), "cores": more.pop("cores", "PE"), **more}
        return make
    return add


def steps(a, b, by):
    return list(range(a, b + 1, by))


ROOT, DIVIDE = "fsqrt d0, d0", "sdiv x20, x20, x21"


def window(filler, k=24, before="", chain="fp", unit=1, ke=12):
    """Chain A, `before`, N fillers, chain B; both chains start from where both ended a pass ago. A is short enough not to fill a scheduler itself: `ke` links on an efficiency core.
    The integer chains are divisions and then multiplications, as an efficiency core has one divider, busy for all 7 cycles."""
    a, b, join = (ROOT, "fsqrt d1, d1", "fmax d0, d0, d1; fmov d1, d0") if chain == "fp" else (DIVIDE, "mul x22, x22, x21", "and x20, x20, x22; mov x22, x20")

    def make(n, core="P"):
        m = k if core == "P" else ke
        body = [(m, a), *([(1, before)] if before else []), (n // unit, filler), *([(1, "; ".join(lines(filler)[:n % unit]))] if n % unit else []), (m if chain == "fp" else m * 7 // 3, b), (1, join)]
        return straight(body, setup="mov x21, #1; mov x20, #1; mov x22, #1")
    make.jump = lambda core: (13 if chain == "fp" else 7) * (k if core == "P" else ke)
    return make


def fits(name, title, filler, xs, **how):
    fine = how.pop("fine", 1)
    experiment(name, title, xs=xs, find="fits", fine=fine, x="instructions between", y="cycles a pass", what=filler)(window(filler, **how))


W = "One chain, N of these, a second chain"
fits("nops", "No-ops in flight", "nop", {"P": steps(200, 3400, 100), "E": steps(50, 1100, 25)}, k=44, ke=14, fine=8)
fits("adds", "Integer results in flight", "add x5, x6, x7", {"P": steps(40, 760, 20), "E": steps(10, 300, 10)})
fits("compares", "Flag results in flight", "cmp x6, x7", {"P": steps(20, 400, 10), "E": steps(5, 200, 5)})
fits("adds_flags", "Results that write a register and the flags", "adds x5, x6, x7", {"P": steps(20, 400, 10), "E": steps(5, 200, 5)})
fits("vectors", "Vector results in flight", "fadd v5.4s, v6.4s, v7.4s", {"P": steps(40, 760, 20), "E": steps(10, 300, 10)}, chain="int", k=40)
fits("both", "Integer and vector results, one of each in turn", "add x5, x6, x7; fadd v5.4s, v6.4s, v7.4s", {"P": steps(40, 1000, 24), "E": steps(10, 400, 10)}, unit=2, fine=2)
fits("moves", "Copies of a register in flight", "mov x5, x6", {"P": steps(100, 2600, 100), "E": steps(20, 800, 20)}, k=36, ke=13, fine=8)
fits("constants", "Constants in flight", "mov x5, #7", {"P": steps(40, 1000, 24), "E": steps(10, 400, 10)}, fine=2)
fits("loads", "Loads in flight", "ldr x5, [x1]", {"P": steps(20, 420, 10), "E": steps(5, 200, 5)})
fits("stores", "Stores in flight", "str x5, [x1, #8]", {"P": steps(20, 400, 10), "E": steps(4, 160, 4)})
OLDER = "fmov x9, d0; and x9, x9, #1; ldr x10, [x1, x9]"         # an older load whose address isn't known: nothing after it may be let go
fits("load_queue", "Loads behind a load without an address", "ldr x5, [x1]", {"P": steps(20, 420, 10), "E": steps(5, 200, 5)}, before=OLDER)
fits("store_queue", "Stores behind a load without an address", "str x5, [x1, #8]", {"P": steps(10, 400, 10), "E": steps(4, 160, 4)}, before=OLDER)
fits("untaken", "Branches in flight, none taken", "tbnz x6, #5, 1f; 1:", {"P": steps(20, 500, 12), "E": steps(5, 200, 5)})
fits("groups", "Loads, stores and branches in turn", "ldr x5, [x1]; str x5, [x1, #8]; tbnz x6, #5, 1f; 1:; tbnz x6, #5, 1f; 1:", {"P": steps(40, 720, 20), "E": steps(8, 240, 8)}, unit=4, fine=4)
fits("groups_ls", "Loads and stores in turn", "ldr x5, [x1]; str x5, [x1, #8]", {"P": steps(20, 420, 10), "E": steps(4, 160, 4)}, unit=2, fine=2)
fits("load_nops", "A load and six no-ops in turn", "ldr x5, [x1]" + "; nop" * 6, {"P": steps(140, 2660, 70), "E": steps(28, 700, 14)}, unit=7, k=44, ke=14, fine=7)

WAIT = "fmov x5, d0"                    # an integer that isn't there before chain A is through
ZERO = "fmov x5, d0; and x5, x5, #1"    # the same, and always 0: an address
SCHED = {"P": steps(8, 320, 8), "E": steps(2, 128, 3)}
for n_, t_, f_, more_ in (
        ("wait_add", "Adds that wait", "add x6, x5, x5", {}), ("wait_flags", "Compares that wait", "cmp x5, x6", {}), ("wait_mul", "Multiplies that wait", "mul x6, x5, x5", {}),
        ("wait_div", "Divisions that wait", "sdiv x6, x5, x7", {}), ("wait_bits", "Bit-field moves that wait", "bfi x6, x5, #3, #5", {}), ("wait_branch", "Branches that wait, none taken", "tbnz x5, #0, 1f; 1:", {}),
        ("wait_select", "Selects that wait", "csel x6, x5, x7, eq", {}), ("wait_load", "Loads whose address waits", "ldr x6, [x1, x5]", {"before": ZERO}),
        ("wait_store", "Stores whose address waits", "str x7, [x1, x5]", {"before": ZERO}), ("wait_data", "Stores whose data waits", "str x5, [x1, #8]", {})):
    fits(n_, t_, f_, SCHED, before=more_.get("before", WAIT))
fits("wait_fp", "Vector adds that wait", "fadd v6.4s, v5.4s, v5.4s", {"P": steps(8, 400, 8), "E": steps(2, 128, 3)}, chain="int", k=40, before="fmov d5, x20")
fits("wait_fdiv", "Vector divisions that wait", "fdiv s6, s5, s5", {"P": steps(8, 400, 8), "E": steps(2, 128, 3)}, chain="int", k=40, before="fmov d5, x20")


def rate(ops, copies=480):
    """Copies of some instructions that don't wait for each other: each gets results registers in turn."""
    out = []
    for i in range(copies):
        for o in ops:
            out.append(o.replace("{d}", str(3 + i % 5)).replace("{v}", str(4 + i % 28)))
    return straight([(1, "; ".join(out))], each=copies)


RATES = {
    "nop": "nop", "mov x, x": "mov x{d}, x9", "mov w, w": "mov w{d}, w9", "mov x, #0": "mov x{d}, #0", "mov x, #7": "mov x{d}, #7", "mov x, xzr": "mov x{d}, xzr",
    "eor x, x, x": "eor x{d}, x9, x9", "movi v, #0": "movi v{v}.2d, #0", "movi v, #1": "movi v{v}.4s, #1", "fmov v, #1.0": "fmov v{v}.4s, #1.0", "mov v, v": "mov v{v}.16b, v1.16b", "fmov d, d": "fmov d{v}, d1", "eor v, v, v": "eor v{v}.16b, v1.16b, v1.16b",
    "adr": "adr x{d}, #64", "adrp": "adrp x{d}, #0", "eor x, x, y": "eor x{d}, x9, x10", "and x, x, y": "and x{d}, x9, x10", "sub x, x, y": "sub x{d}, x9, x10",
    "add": "add x{d}, x9, x10", "add #": "add x{d}, x9, #1", "add, lsl #3": "add x{d}, x9, x10, lsl #3", "add, lsl #7": "add x{d}, x9, x10, lsl #7", "add, sxtw": "add x{d}, x9, w10, sxtw", "adds": "adds x{d}, x9, x10", "cmp": "cmp x9, x10", "adc": "adc x{d}, x9, x10",
    "csel": "csel x{d}, x9, x10, eq", "lsl #": "lsl x{d}, x9, #3", "lsl x": "lsl x{d}, x9, x10", "ubfx": "ubfx x{d}, x9, #3, #5", "bfi": "bfi x{d}, x9, #3, #5", "extr": "extr x{d}, x9, x10, #5", "clz": "clz x{d}, x9", "rbit": "rbit x{d}, x9", "rev": "rev x{d}, x9",
    "mul": "mul x{d}, x9, x10", "madd": "madd x{d}, x9, x10, x11", "umulh": "umulh x{d}, x9, x10", "smull": "smull x{d}, w9, w10", "crc32x": "crc32x w{d}, w9, x10", "sdiv": "sdiv x{d}, x9, x10",
    "b.ne, not taken": "b.ne .+64", "tbnz, not taken": "tbnz x9, #5, .+64", "cbz, not taken": "cbz x9, .+64", "tbnz, to the next": "tbnz x9, #5, 1f; 1:", "b, to the next": "b 1f; 1:", "tbz, taken": "tbz x9, #5, 1f; 1:",
    "ldr x": "ldr x{d}, [x1, #16]", "ldr q": "ldr q{v}, [x1, #16]", "ldp x": "ldp x3, x4, [x1, #16]", "ldp q": "ldp q4, q5, [x1, #32]", "ldr x, index": "ldr x{d}, [x1, x8, lsl #3]", "ldr x, post": "ldr x{d}, [x1], #0", "str x": "str x9, [x1, #256]", "str q": "str q1, [x1, #256]", "stp x": "stp x9, x10, [x1, #256]", "stp q": "stp q1, q2, [x1, #256]",
    "fmov x, d": "fmov x{d}, d1", "fmov d, x": "fmov d{v}, x9", "fadd": "fadd v{v}.4s, v1.4s, v2.4s", "fmul": "fmul v{v}.4s, v1.4s, v2.4s", "fmla": "fmla v{v}.4s, v1.4s, v2.4s", "fcmp": "fcmp d1, d2", "fcsel": "fcsel d{v}, d1, d2, eq", "fmax": "fmax v{v}.4s, v1.4s, v2.4s",
    "fdiv s": "fdiv s{v}, s1, s2", "fdiv d": "fdiv d{v}, d1, d2", "fdiv 4s": "fdiv v{v}.4s, v1.4s, v2.4s", "fsqrt d": "fsqrt d{v}, d1", "frecpe": "frecpe v{v}.4s, v1.4s", "scvtf v": "scvtf v{v}.4s, v1.4s", "fcvtzs v": "fcvtzs v{v}.4s, v1.4s", "scvtf d, x": "scvtf d{v}, x9", "fcvtzs x, d": "fcvtzs x{d}, d1",
    "add v": "add v{v}.4s, v1.4s, v2.4s", "mul v": "mul v{v}.4s, v1.4s, v2.4s", "sdot": "sdot v{v}.4s, v1.16b, v2.16b", "smmla": "smmla v{v}.4s, v1.16b, v2.16b", "bfdot": "bfdot v{v}.4s, v1.8h, v2.8h", "tbl": "tbl v{v}.16b, {v1.16b}, v2.16b", "zip1": "zip1 v{v}.4s, v1.4s, v2.4s", "ext": "ext v{v}.16b, v1.16b, v2.16b, #3", "addv": "addv s{v}, v1.4s", "uaddlv": "uaddlv h{v}, v1.16b",
    "sshr v": "sshr v{v}.4s, v1.4s, #3", "aese": "aese v{v}.16b, v1.16b", "aesmc": "aesmc v{v}.16b, v1.16b", "sha256h": "sha256h q{v}, q1, v2.4s", "pmull": "pmull v{v}.1q, v1.1d, v2.1d", "umov w": "umov w{d}, v1.s[1]", "ins": "ins v{v}.s[1], w9", "dup": "dup v{v}.4s, w9", "cnt": "cnt v{v}.16b, v1.16b",
}


@experiment("rates", "How many of one instruction go through in a cycle", xs=list(RATES), find="table", x="instruction", y="cycles each")
def _(x):
    return rate([RATES[x]])


PAIRS = [("mul", "sdiv"), ("mul", "crc32x"), ("mul", "bfi"), ("sdiv", "bfi"), ("mul", "add"), ("cmp", "tbnz, not taken"), ("cmp", "csel"), ("csel", "tbnz, not taken"), ("adds", "mul"), ("cmp", "bfi"), ("tbnz, not taken", "mul"), ("tbnz, not taken", "add"), ("cmp", "add"), ("fmov x, d", "mul"),
         ("fmov x, d", "add"), ("fmov x, d", "fadd"), ("fmov x, d", "fcsel"), ("fcmp", "fadd"), ("fcmp", "fcsel"), ("fdiv s", "fcmp"), ("fsqrt d", "fdiv d"), ("fdiv s", "fadd"), ("fmov d, x", "ldr x"), ("fmov d, x", "str x"), ("fmov d, x", "add"), ("fmov d, x", "fadd"), ("ldr x", "str x"), ("ldr q", "ldr x"),
         ("str q", "str x"), ("str x", "add"), ("str x", "fadd"), ("aese", "fadd"), ("fadd", "add v"), ("fadd", "fmul"), ("add", "fadd"), ("scvtf d, x", "ldr x"), ("fcvtzs x, d", "fadd"), ("sha256h", "fdiv s"), ("adr", "add"), ("extr", "bfi"), ("lsl x", "add"), ("add, lsl #7", "add"), ("fcmp", "fmov x, d"), ("add, lsl #7", "mul")]


@experiment("pairs", "Two instructions together: do they want the same unit?", xs=[f"{a} + {b}" for a, b in PAIRS], find="table", x="instructions", y="cycles for one of each")
def _(x):
    a, b = x.split(" + ")
    return rate([RATES[a], RATES[b]])


# one after another, each needing the last: a copy or a zero that never reaches a unit adds nothing to a chain
CHAINS = {
    "add": "add x3, x3, x9", "mov x, x": "mov x4, x3; mov x3, x4", "mov w, w": "mov w4, w3; mov w3, w4", "add; mov x, x": "add x4, x3, x9; mov x3, x4", "add; mov w, w": "add x4, x3, x9; mov w3, w4", "add; eor x, x, x": "add x3, x3, x9; eor x3, x3, x3", "add; sub x, x, x": "add x3, x3, x9; sub x3, x3, x3",
    "add; mov x, #0": "add x3, x3, x9; mov x3, #0", "add; and x, x, xzr": "add x3, x3, x9; and x3, x3, xzr", "add; orr x, x, #0 by add": "add x3, x3, x9; add x3, x3, #0",
    "fadd": "fadd v3.4s, v3.4s, v1.4s", "fadd; mov v, v": "fadd v4.4s, v3.4s, v1.4s; mov v3.16b, v4.16b", "fadd; fmov d, d": "fadd d4, d3, d1; fmov d3, d4", "fadd; eor v, v, v": "fadd v3.4s, v3.4s, v1.4s; eor v3.16b, v3.16b, v3.16b", "fadd; movi v, #0": "fadd v3.4s, v3.4s, v1.4s; movi v3.2d, #0", "fadd d": "fadd d3, d3, d1", "fmla, addend": "fmla v3.4s, v1.4s, v2.4s", "fmla, factor": "fmla v4.4s, v3.4s, v2.4s; mov v3.16b, v4.16b",
    "fmov x, d; fmov d, x": "fmov x3, d3; fmov d3, x3", "madd, addend": "madd x3, x9, x10, x3", "mul": "mul x3, x3, x9", "add, lsl #3": "add x3, x9, x3, lsl #3", "add, lsl #7": "add x3, x9, x3, lsl #7", "csel": "csel x3, x3, x9, eq", "bfi": "bfi x3, x3, #3, #5", "aese": "aese v3.16b, v1.16b", "aese; aesmc": "aese v3.16b, v1.16b; aesmc v3.16b, v3.16b", "aese; nop; aesmc": "aese v3.16b, v1.16b; nop; aesmc v3.16b, v3.16b",
    "sdiv": "sdiv x3, x3, x9", "fdiv d": "fdiv d3, d3, d1", "fsqrt d": "fsqrt d3, d3", "adc through the flags": "adcs x3, x9, x10", "ldr x, zero": "ldr x3, [x1, x3]",
}


@experiment("chains", "One needs the last: latency, and what adds none", xs=list(CHAINS), find="table", x="instructions", y="cycles for one of each")
def _(x):
    return straight([(48, CHAINS[x])], each=48, setup="mov x3, #0" if "ldr" in x else "")


# A pair beside each other, and the same two with a no-op moved between them. The work is the same, so a difference is the joining.
JOIN = {
    "cmp + b.eq": ("cmp x9, x10", "b.ne 1f; 1:"), "subs + b.eq": ("subs x3, x9, x10", "b.ne 1f; 1:"), "adds + b.eq": ("adds x3, x9, x10", "b.eq 1f; 1:"), "tst + b.eq": ("tst x9, x10", "b.eq 1f; 1:"), "cmp, lsl #3 + b.eq": ("cmp x9, x10, lsl #3", "b.eq 1f; 1:"), "cmp # + b.eq": ("cmp x9, #1", "b.ne 1f; 1:"), "ccmp + b.eq": ("ccmp x9, x10, #0, eq", "b.mi 1f; 1:"), "fcmp + b.eq": ("fcmp d1, d2", "b.mi 1f; 1:"),
    "add + cbz": ("add x3, x9, x10", "cbz x3, 1f; 1:"), "sub # + cbnz": ("sub x3, x9, #2", "cbz x3, 1f; 1:"), "and + cbz": ("and x3, x9, x10", "cbz x3, 1f; 1:"), "ldr + cbz": ("ldr x3, [x1, #16]", "cbnz x3, 1f; 1:"), "cmp + csel": ("cmp x9, x10", "csel x3, x9, x10, eq"), "cmp + cset": ("cmp x9, x10", "cset x3, eq"),
    "mov + movk": ("mov x3, #7", "movk x3, #7, lsl #16"), "adrp + add": ("adrp x3, #0", "add x3, x3, #16"), "adrp + ldr": ("adrp x3, #0", "ldr x3, [x3, #16]"), "mul + umulh": ("mul x3, x9, x10", "umulh x4, x9, x10"), "sdiv + msub": ("sdiv x3, x9, x10", "msub x4, x3, x10, x9"), "lsl + add": ("lsl x3, x9, #4", "add x3, x3, x10"), "add + ldr": ("add x3, x1, #16", "ldr x3, [x3]"),
    "aese + aesmc": ("aese v16.16b, v1.16b", "aesmc v16.16b, v16.16b"), "aese + eor": ("aese v16.16b, v1.16b", "eor v16.16b, v16.16b, v2.16b"), "pmull + eor": ("pmull v16.1q, v1.1d, v2.1d", "eor v16.16b, v16.16b, v2.16b"), "fmul + fadd": ("fmul v16.4s, v1.4s, v2.4s", "fadd v16.4s, v16.4s, v2.4s"), "ldr + ldr, next": ("ldr x3, [x1, #16]", "ldr x4, [x1, #24]"), "str + str, next": ("str x9, [x1, #16]", "str x9, [x1, #24]"),
}


@experiment("joins", "Two instructions side by side, against the same two apart", xs=[f"{k}, {w}" for k in JOIN for w in ("beside", "apart")], find="joins", x="instructions", y="cycles for a pair and its no-ops")
def _(x):
    k, how = x.rsplit(", ", 1)
    a, b = JOIN[k]
    pad = 16
    return straight([(24, "; ".join([a, b, *["nop"] * pad] if how == "beside" else [a, *["nop"] * 5, b, *["nop"] * (pad - 5)]))], each=24)


# ---------------------------------------------------------------- a store, then a load of the same place

COUNT = "ldr x3, [x1]; add x3, x3, #1; str x3, [x1]"            # a chain through memory: 1 cycle for the add, and what the hand-over costs
GAPS = [*range(0, 25), 28, 32, 36, 40, 48, 56, 64, 80, 96, 128, 192, 256]


@experiment("hand_gap", "A counter in memory, by how many no-ops follow its store", xs=GAPS, find="table", x="no-ops between the store and the next load", y="cycles a turn", samples=9, rounds=9)
def _(n):
    return straight([(1, COUNT), (n, "nop")])


@experiment("hand_adds", "The same with adds that have nothing to do with it", xs=GAPS, find="table", x="adds between the store and the next load", y="cycles a turn", samples=9, rounds=9)
def _(n):
    return straight([(1, COUNT), (n, "add x5, x6, x7")])


@experiment("hand_wait", "The same with a chain of adds between the load and the store", xs=[*range(0, 21), 24, 32, 48], find="table", x="adds in a chain before the store", y="cycles a turn", samples=9, rounds=9)
def _(n):
    return straight([(1, "ldr x3, [x1]; add x3, x3, #1"), (n, "add x3, x3, #1"), (1, "str x3, [x1]")])


@experiment("hand_copies", "Several such counters' steps in a turn, all of one place", xs=[1, 2, 3, 4, 5, 6, 7, 8, 10, 12, 16, 24, 32, 48, 64, 96, 128, 192, 256], find="table", x="steps in a turn", y="cycles a step", samples=9, rounds=9)
def _(n):
    return straight([(n, COUNT)], each=n)


@experiment("hand_spread", "The same steps, each with 12 no-ops after it", xs=[1, 2, 3, 4, 5, 6, 7, 8, 10, 12, 16, 24, 32, 48, 64, 96, 128, 192, 256], find="table", x="steps in a turn", y="cycles a step", samples=9, rounds=9)
def _(n):
    return straight([(n, COUNT + "; nop" * 12)], each=n)


HANDS = {
    "8 bytes": COUNT, "4 bytes": COUNT.replace("x3", "w3"), "1 byte": "ldrb w3, [x1]; add w3, w3, #1; strb w3, [x1]", "a double": "ldr d3, [x1]; fadd d3, d3, d1; str d3, [x1]", "16 bytes": "ldr q3, [x1]; add v3.4s, v3.4s, v1.4s; str q3, [x1]",
    "a pair": "ldp x3, x4, [x1]; add x3, x3, #1; add x4, x4, #1; stp x3, x4, [x1]", "store 8, load 4": "ldr w3, [x1]; add x3, x3, #1; str x3, [x1]", "store 8, load its upper 4": "ldr w3, [x1, #4]; add x3, x3, #1; str x3, [x1]",
    "store 4, load 8": "ldr x3, [x1]; add x3, x3, #1; str w3, [x1]", "over a 64-byte line": "ldr x3, [x1, #60]; add x3, x3, #1; str x3, [x1, #60]", "over a 16 KB page": "ldr x3, [x9]; add x3, x3, #1; str x3, [x9]",
    "another base register": "ldr x3, [x9]; add x3, x3, #1; str x3, [x1]", "an index": "ldr x3, [x1, x8, lsl #3]; add x3, x3, #1; str x3, [x1, x8, lsl #3]", "the address is computed anew each time": "add x9, x1, x8; ldr x3, [x9]; add x3, x3, #1; add x10, x1, x8; str x3, [x10]",
    "a new place each turn": "ldr x3, [x9]; add x3, x3, #1; str x3, [x9, #8]!; and x9, x9, x10; orr x9, x9, x1", "a store of something else between": "ldr x3, [x1]; add x3, x3, #1; str x3, [x1]; str x5, [x1, #256]",
    "a load of something else between": "ldr x3, [x1]; add x3, x3, #1; str x3, [x1]; ldr x5, [x1, #256]", "the stack": "ldr x3, [sp]; add x3, x3, #1; str x3, [sp]", "two places in turn": COUNT + "; " + COUNT.replace("x3", "x4").replace("[x1]", "[x1, #512]"),
    "the value doesn't change": "ldr x3, [x1]; add x3, x3, #0; str x3, [x1]", "a barrier between": COUNT + "; dmb ish",
}
MASK = {"over a 16 KB page": "add x9, x1, #4, lsl #12; sub x9, x9, #4", "another base register": "mov x9, x1", "a new place each turn": "mov x9, x1; mov x10, #0x7f8; orr x10, x10, x1"}


# Eight or seven integer units and nine places: with a branch or a pair in it a cycle's worth fits into the units only if the two go as one, or if a branch has a unit of its own.
FULL = {"8 adds, a no-op": "add x5, x6, x7; " * 8 + "nop", "9 adds": "add x5, x6, x7; " * 9, "8 adds, a branch": "add x5, x6, x7; " * 8 + "tbnz x9, #5, .+64", "7 adds, cmp and b.ne beside": "add x5, x6, x7; " * 7 + "cmp x9, x10; b.ne .+64",
        "7 adds, cmp and b.ne apart": "add x5, x6, x7; " * 3 + "cmp x9, x10; " + "add x5, x6, x7; " * 4 + "b.ne .+64", "7 adds, add and cbz beside": "add x5, x6, x7; " * 7 + "add x4, x9, x10; cbz x4, .+64",
        "7 adds, add and cbz apart": "add x4, x9, x10; " + "add x5, x6, x7; " * 7 + "cbz x4, .+64", "7 adds, a branch, a no-op": "add x5, x6, x7; " * 7 + "tbnz x9, #5, .+64; nop", "6 adds, 2 branches, a no-op": "add x5, x6, x7; " * 6 + "tbnz x9, #5, .+64; tbnz x9, #6, .+64; nop",
        "7 adds, 2 branches": "add x5, x6, x7; " * 7 + "tbnz x9, #5, .+64; tbnz x9, #6, .+64", "4 cmp, 4 adds, a branch": "cmp x9, x10; add x5, x6, x7; " * 4 + "tbnz x9, #5, .+64", "3 cmp, 2 branches": "cmp x9, x10; " * 3 + "tbnz x9, #5, .+64; tbnz x9, #6, .+64",
        "2 cmp, 2 branches": "cmp x9, x10; " * 2 + "tbnz x9, #5, .+64; tbnz x9, #6, .+64", "2 mul, 2 branches": "mul x5, x9, x10; mul x6, x9, x10; tbnz x9, #5, .+64; tbnz x9, #6, .+64", "2 mul, 2 cmp": "mul x5, x9, x10; mul x6, x9, x10; cmp x9, x10; cmp x9, x10",
        "2 mul, 3 cmp": "mul x5, x9, x10; mul x6, x9, x10; " + "cmp x9, x10; " * 3, "2 mul, 6 adds": "mul x5, x9, x10; mul x6, x9, x10; " + "add x5, x6, x7; " * 6, "2 mul, bfi": "mul x5, x9, x10; mul x6, x9, x10; bfi x4, x9, #3, #5",
        "mul, bfi, crc32x": "mul x5, x9, x10; bfi x4, x9, #3, #5; crc32x w3, w9, x10", "bfi, crc32x": "bfi x4, x9, #3, #5; crc32x w3, w9, x10", "3 ldr, 2 str": "ldr x3, [x1, #16]; ldr x4, [x1, #24]; ldr x5, [x1, #32]; str x9, [x1, #512]; str x9, [x1, #520]",
        "2 ldr, 2 str": "ldr x3, [x1, #16]; ldr x4, [x1, #24]; str x9, [x1, #512]; str x9, [x1, #520]", "2 ldr, 1 str": "ldr x3, [x1, #16]; ldr x4, [x1, #24]; str x9, [x1, #512]", "3 ldr, 1 str": "ldr x3, [x1, #16]; ldr x4, [x1, #24]; ldr x5, [x1, #32]; str x9, [x1, #512]"}


@experiment("full", "One cycle's worth of a mixture: what shares a unit", xs=list(FULL), find="table", x="instructions", y="cycles for all of them")
def _(x):
    return straight([(40, FULL[x])], each=40)


@experiment("hands", "Which hand-overs are quick", xs=[f"{k}, {w}" for k in HANDS for w in ("tight", "with 12 no-ops")], find="table", x="what is handed over", y="cycles a turn", samples=9, rounds=9)
def _(x):
    k, how = x.rsplit(", ", 1)
    return straight([(1, HANDS[k]), (0 if how == "tight" else 12, "nop")], setup=MASK.get(k, ""), memory=65536)


@experiment("hand_once", "A hand-over that nothing before it holds up: a store, no-ops, its load, and a chain that needs the load", xs=[0, 1, 2, 4, 6, 8, 12, 16, 24, 32, 48, 64, 96, 128, 200], find="table", x="no-ops between the store and the load", y="cycles a turn", samples=9, rounds=9)
def _(n):
    return straight([(1, "str x3, [x1]"), (n, "nop"), (1, "ldr x4, [x1]; and x3, x4, x3"), (12, "mul x3, x3, x21")], setup="mov x21, #1")


@experiment("hand_rule", "The rule, tried on cases made after it: the store D instructions before its load, in a loop of L", xs=[f"D {d}, L {n}" for n in (11, 13, 14, 16, 17, 19, 20, 22) for d in range(1, min(12, n - 5))],
            find="table", x="instructions", y="cycles a turn", samples=9, rounds=9)
def _(x):
    d, n = (int(v.split()[1]) for v in x.split(", "))
    return straight([(1, "str x3, [x1]"), (d - 1, "nop"), (1, "ldr x3, [x1]; add x3, x3, #1"), (n - d - 5, "nop")])


def hand_rule(d, n, wide=9, cost=6):
    """What the rule says a turn takes, written before it was measured: a hand-over costs `cost` when both are renamed in one cycle, which happens to (wide - D) of `wide` turns, and else nothing."""
    return max(n / wide, 1 + cost * max(0, wide - d) / wide)


@experiment("hand_fixed", "A loop of 9, so the pair stands at the same places of every group: by how far the loop is moved", xs=[f"D {d}, moved {m}" for d in (1, 3) for m in range(9)], find="table", x="instructions", y="cycles a turn", samples=9, rounds=9)
def _(x):
    d, m = (int(v.split()[-1]) for v in x.split(", "))
    return straight([(1, "str x3, [x1]"), (d - 1, "nop"), (1, "ldr x3, [x1]; add x3, x3, #1"), (4 - d, "nop")], setup="; ".join(["nop"] * m))


# ---------------------------------------------------------------- the front end


@experiment("loop_size", "A loop of no-ops, by its length", xs=[*range(4, 40), 41, 44, 48, 49, 50, 56, 63, 64, 65, 66, 72], find="table", x="instructions in the loop", y="cycles a turn")
def _(n):
    return straight([(n - 3, "nop")])


ENDS = {"subs, b.ne": ("subs x3, x3, #1; b.ne 1b", 0), "subs, no-op, b.ne": ("subs x3, x3, #1; nop; b.ne 1b", 1), "sub, cbnz": ("sub x3, x3, #1; cbnz x3, 1b", 0), "sub, no-op, cbnz": ("sub x3, x3, #1; nop; cbnz x3, 1b", 1),
        "sub, cmp, b.ne": ("sub x3, x3, #1; cmp x3, #0; b.ne 1b", 1)}


@experiment("loop_end", "A loop of no-ops, by its length and what ends it: 1/9 less if the last two take one place at decode (1/5 on an efficiency core)", xs=[f"{k}, {n}" for k in ENDS for n in (11, 12, 13, 14, 15, 16)], find="table", x="what ends it, and how many instructions in all", y="cycles a turn")
def _(x):
    k, n = x.rsplit(", ", 1)
    end, more = ENDS[k]
    return straight([(1, "; ".join(["mov x3, #4000", "1: nop", *["nop"] * (int(n) - 3 - more), end]))], each=4000)


for n_, f_, xs_, k_ in (("nops", "nop", {"P": steps(200, 2000, 200), "E": steps(80, 640, 80)}, 1), ("loads", "ldr x5, [x1]", {"P": steps(40, 280, 40), "E": steps(16, 96, 16)}, 1), ("adds", "add x5, x6, x7", {"P": steps(40, 320, 40), "E": steps(16, 112, 16)}, 1),
                          ("vectors", "fadd v5.4s, v6.4s, v7.4s", {"P": steps(40, 320, 40), "E": steps(16, 112, 16)}, 1), ("moves", "mov x5, x6", {"P": steps(80, 600, 80), "E": steps(16, 112, 16)}, 1)):
    experiment(f"leave_{n_}", f"How fast {n_} leave: a chain, N of these that are long done, and an isb, which waits until all have left", xs=xs_, find="slope", x="instructions that wait to leave", y="cycles a pass", what=f_)(
        lambda n, f=f_: straight([(44, ROOT), (n, f), (1, "isb")]))

def ring(n, gap, scatter=0):
    """n jumps, each to the next, `gap` bytes apart; with `scatter`, at another line of each page."""
    at = [i * gap + (i * 7 % 61 * 256 + 64 if scatter else 0) for i in range(n)] if scatter else [i * gap for i in range(n)]
    at[0] = 0
    last = n * gap + 64
    return placed([(a, 1, "0x" + jump(a, b)) for a, b in zip(at, [*at[1:], last])], last, each=n)


def even(n, gap):
    """The same with one chunk repeated: the jump is the same word everywhere."""
    return placed([(0, 1, "0x" + "".join([jump(0, gap)] + ["d503201f"] * (gap // 4 - 1)) * 1)] if n == 1 else [(0, n, "0x" + jump(0, gap) + "d503201f" * (gap // 4 - 1))], n * gap, each=n)


COUNTS = [16, 64, 256, 512, 768, 1024, 1280, 1536, 2048, 3072, 4096, 6144, 8192, 12288, 16384, 24576, 32768, 49152]
for gap_ in (4, 8, 16, 32, 64):
    experiment(f"jumps_{gap_}", f"Taken jumps, {gap_} bytes apart", xs=[n for n in COUNTS if n * gap_ <= 1 << 20], find="table", x="jumps in the loop", y="cycles a jump")(lambda n, gap=gap_: even(n, gap))


@experiment("code_size", "No-ops, by how much code the loop is", xs=[16 << i for i in range(0, 5)] + [96, 128, 160, 176, 192, 208, 224, 256, 384, 512, 1024, 2048, 4096], find="table", x="KB of code", y="cycles an instruction")
def _(kb):
    return straight([(kb * 256, "nop")], each=kb * 256)


@experiment("code_pages", "One jump in each page of code", xs=[8, 32, 64, 96, 112, 128, 144, 160, 176, 184, 192, 200, 208, 224, 256, 320, 384, 512, 768, 1024, 1536, 2048, 3072], find="table", x="pages", y="cycles a jump")
def _(n):
    return ring(n, 16384, 1)


@experiment("calls", "Calls inside calls, by depth", xs=[2, 4, 8, 16, 24, 28, 30, 31, 32, 33, 34, 36, 40, 44, 48, 49, 50, 51, 52, 54, 56, 60, 64, 72, 80, 96], find="table", x="calls deep", y="cycles a call and its return")
def _(depth):
    one, size = "str x30, [sp, #-16]!; bl 1f; ldr x30, [sp], #16; ret; nop; nop; nop; nop; 1:", 32
    first = 64
    return placed([(0, 1, "0x" + f"{0x94000000 | first // 4:08x}" + jump(4, first + depth * size + 64)), (first, depth, one), (first + depth * size, 1, "ret")], first + depth * size + 64, each=depth)


@experiment("pattern", "One branch that follows a random pattern, by how soon the pattern repeats", xs=[1 << i for i in range(2, 20)], find="table", x="turns until it repeats", y="cycles a turn", cycles=3_000_000)
def _(period):
    return straight([(16, "ldrb w5, [x1, x8]; add x8, x8, #1; and x8, x8, x26; cbnz w5, 1f; add x9, x9, #1; 1:")], memory=1 << 20, kind=2, arg=period, each=16)


LONG = [x for i in range(8, 21) for x in ((1 << i,) if i in (8, 9, 10, 11, 20) else (1 << i, 3 << i - 1))]
FOLLOW = "ldrb w5, [x1, x8]; add x8, x8, #1; and x8, x8, x26; cbnz w5, 1f; add x9, x9, #1; 1:"


def follows(branches):
    """Outcomes read from memory, over and over: `branches` copies of one branch take them in turn. Enough cycles that the longest pattern comes round several times in each sample."""
    def make(period):
        return straight([(branches, FOLLOW)], memory=1 << 21, kind=2, arg=period, each=branches)
    return make


for _n in (1, 16, 256):
    experiment(f"learn_{_n}", f"Random outcomes that come again and again, taken in turn by {_n} branch{'es' * (_n > 1)}", xs=LONG, find="table", x="outcomes until they repeat", y="cycles a turn", cycles=50_000_000, rounds=3, samples=3)(follows(_n))


def recalled(filler):
    """A branch on a random bit that never comes again, `n` other branches, and a second branch on the same bit. As long as the predictor still sees the first one's way, only the first is guessed wrong."""
    def make(n):
        turn = [(1, "madd x9, x9, x10, x11; lsr x5, x9, #63; cbnz x5, 1f; nop; 1:"), (n, filler), (1, "cbnz x5, 1f; nop; 1:")]
        return straight([*turn, (1, "str x9, [x1]")], setup=DICE, each=1)
    return make


def turning(flip, kind=5):
    """One branch that goes the other way every `flip` turns (0: never). Whichever way it goes, a turn makes one jump and runs nearly the same instructions, and the longest chain takes 1 cycle."""
    top = "2: subs x7, x7, #1; b.eq 4f; 3: ldrb w5, [x1, x8]; and x8, x7, x26; cbz w5, 2b; add x9, x9, #1; b 2b; 4:"
    return straight([(1, "mov x7, #4096; b 3f; " + top)], memory=4096, kind=kind, arg=flip, each=4096)


FLIPS = [0, 1, 2, 3, 4, 5, 6, 8, 10, 12, 16, 24, 32, 48, 64, 128, 256]
experiment("turning", "A branch that is guessed right and goes the other way every so often", xs=FLIPS, find="table", x="turns between two changes, 0 for never", y="cycles a turn", cycles=4_000_000, rounds=3, samples=5)(turning)
experiment("turning_random", "The same branch with random outcomes that come again and again", xs=[16, 32, 64, 128, 256, 512, 1024, 2048, 4096], find="table", x="outcomes until they repeat", y="cycles a turn", cycles=20_000_000, rounds=3, samples=5)(
    lambda period: turning(period, 2))


FAR = [0, 4, 8, 16, 24, 32, 48, 64, 80, 96, 112, 128, 160, 192, 224, 256, 320, 384, 448, 512, 640, 768, 1024, 1280, 1536, 2048, 3072]


@experiment("always", "The same branch, always one way", xs=[0, 1], find="table", x="taken", y="cycles a turn", cycles=3_000_000)
def _(taken):
    return straight([(16, "ldrb w5, [x1, x8]; add x8, x8, #1; and x8, x8, x26; cbnz w5, 1f; add x9, x9, #1; 1:")], memory=1 << 20, kind=4 if taken else 0, each=16)


# ---------------------------------------------------------------- reading a number off a curve

def leaps(points, jump):
    """(last that fits, first that doesn't): where B stops overlapping A, half of A's length above the start."""
    p = sorted(points)
    low = statistics.median(y for _, y in p[:5])
    over = [y > low + jump / 2 + x / 30 for x, y in p]
    for i in range(1, len(p)):
        if all(over[i:]) and not over[i - 1]:
            return p[i - 1][0], p[i][0]
    return None


def measure(name, core, more=None):
    e = EXPERIMENTS[name]
    xs = e["xs"].get(core) if isinstance(e["xs"], dict) else e["xs"]
    how = {k: e[k] for k in ("cycles", "rounds", "samples") if k in e}
    key = {f"p{i}": x for i, x in enumerate(xs)}
    given = (lambda x: e["make"](x, core)) if e["find"] == "fits" else e["make"]
    got = run({k: given(x) for k, x in key.items()}, core, **how)
    pts = {x: got[k] for k, x in key.items() if k in got}
    out = {"name": name, "when": datetime.date.today().isoformat(), "at": None}
    if e["find"] == "fits" and pts:
        near = leaps([(x, v["cycles"]) for x, v in pts.items()], e["make"].jump(core))
        for _ in range(2):                                  # then every step between the two, so that the edge is exact
            if not near or near[1] - near[0] <= e["fine"]:
                break
            a, b = near
            by = e["fine"]
            extra = [x for x in range(max(by, a - (b - a)), b + (b - a) + 1, by) if x not in pts]
            got = run({f"p{x}": given(x) for x in extra}, core, **how)
            pts.update({x: got[f"p{x}"] for x in extra if f"p{x}" in got})
            near = leaps([(x, v["cycles"]) for x, v in pts.items()], e["make"].jump(core))
        out["at"] = near
    out["points"] = [[x, round(v["cycles"], 4), round(v["low"], 4), round(v["high"], 4), v["agree"], v["of"]] for x, v in (sorted(pts.items()) if e["find"] == "fits" else pts.items())]
    return out


def kept():
    f = HOME / f"core-{re.sub(r'[^a-z0-9]+', '_', sysctl('machdep.cpu.brand_string').lower())}.json"
    return f, json.loads(f.read_text()) if f.exists() else {}


def save(f, all_):
    f.parent.mkdir(parents=True, exist_ok=True)
    tmp = f.with_suffix(".new")
    tmp.write_text(json.dumps(all_))
    os.replace(tmp, f)


def show(name):
    _, all_ = kept()
    e = EXPERIMENTS[name]
    for core in "PE":
        g = all_.get(f"{name} {core}")
        if g:
            print(f"{CORES[core]}: {e['title']}, {e['y']} by {e['x']}" + (f". Fits {g['at'][0]}, not {g['at'][1]}" if g["at"] else ""))
            top = max(p[1] for p in g["points"])
            for x, c, low, high, agree, of in g["points"]:
                print(f"  {str(x):>28} {c:>9.3f}  {low:>9.3f} to {high:<9.3f}{agree}/{of} {'#' * round(40 * c / top)}")


# ---------------------------------------------------------------- three values this file and the chip page once disagreed on

FMLA = {"its own sum, 4 registers": (4, 0), "its own sum, 8 registers": (8, 0), "its own sum, 16 registers": (16, 0), "its own sum, 24 registers": (24, 0), "its own sum, 28 registers": (28, 0), "a new sum each time": (24, 1)}


@experiment("fmla_rate", "Multiply-and-adds a cycle, by what each adds to", xs=list(FMLA), find="table", x="what is added to", y="cycles each", samples=9, rounds=9)
def _(x):
    n, fresh = FMLA[x]
    return straight([(4, "; ".join((f"mov v{4 + i % n}.16b, v3.16b; " if fresh else "") + f"fmla v{4 + i % n}.4s, v1.4s, v2.4s" for i in range(n * 5)))], each=n * 20)


def behind(filler, before=OLDER, k=24, ke=12):
    """As `window`, but the second chain starts from a load of its own, so it also needs a place among the loads."""
    def make(n, core="P"):
        m = k if core == "P" else ke
        return straight([(m, ROOT), (1, before), (n, filler), (1, "ldr d1, [x1, #64]; fmax d1, d1, d2"), (m, "fsqrt d1, d1"), (1, "fmax d0, d0, d1")], setup="mov x21, #1; mov x20, #1; mov x22, #1")
    make.jump = lambda core: 13 * (k if core == "P" else ke)
    return make


for n_, t_, f_, a_ in (("loads_then_load", "Loads behind a load without an address, and then one more load that a chain waits for", "ldr x5, [x1]", {"P": steps(20, 420, 10), "E": steps(5, 200, 5)}),
                       ("stores_then_load", "Stores behind a load without an address, and then a load that a chain waits for", "str x5, [x1, #8]", {"P": steps(10, 400, 10), "E": steps(4, 160, 4)})):
    experiment(n_, t_, xs=a_, find="fits", fine=1, x="instructions between", y="cycles a pass", what=f_)(behind(f_))


SHORT = [f"{k} no-ops, {w}" for k in range(7) for w in ("clean", "held up")]


@experiment("hand_short", "A counter in memory in a loop shorter than the core is wide: started on an empty core, and behind a long chain that lets what is fetched pile up", xs=SHORT, find="table", x="no-ops, and how it starts", y="cycles a turn", samples=9, rounds=9)
def _(x):
    k, w = x.split(" no-ops, ")
    start = "isb" if w == "clean" else "; ".join([ROOT] * 40 + ["fmov x3, d0", "str x3, [x1]"])
    return straight([(1, "; ".join(["mov x4, #6000", start, "1: ldr x3, [x1]; add x3, x3, #1; str x3, [x1]", *["nop"] * int(k), "subs x4, x4, #1; b.ne 1b"]))], each=6000)


GUESS = [f"{w}, {k} adds" for w in ("random", "steady") for k in (0, 2, 4, 8, 16, 32)]
DICE = "mov x10, #0x4c95; movk x10, #0xf42d, lsl #16; movk x10, #0x4c95, lsl #32; movk x10, #0x5851, lsl #48; mov x12, #0; ldr x9, [x1]"      # Knuth's generator; it goes on where the last call ended, so that nothing repeats


experiment("far_taken", "A branch that goes the way of an earlier one, by how many jumps lie between", xs=FAR, find="table", x="jumps between", y="cycles a turn", cycles=2_000_000, rounds=3, samples=5)(recalled("b 1f; 1:"))
experiment("far_passed", "The same, with branches that don't jump between", xs=FAR, find="table", x="branches between", y="cycles a turn", cycles=2_000_000, rounds=3, samples=5)(recalled("cbnz x12, 1f; 1:"))
experiment("far_steady", "The same with nothing random, for what the jumps cost by themselves", xs=FAR, find="table", x="jumps between", y="cycles a turn", cycles=2_000_000, rounds=3, samples=5)(
    lambda n: straight([(1, "madd x9, x9, x10, x11; lsr x5, x12, #63; cbnz x5, 1f; nop; 1:"), (n, "b 1f; 1:"), (1, "cbnz x5, 1f; nop; 1:"), (1, "str x9, [x1]")], setup=DICE, each=1))


def seen_from(x):
    """The random case and the steady one, by turns, so that what else goes on meets both."""
    how, n = x.split(", ")
    if how == "random":
        return recalled("b 1f; 1:")(int(n))
    return straight([(1, "madd x9, x9, x10, x11; lsr x5, x12, #63; cbnz x5, 1f; nop; 1:"), (int(n), "b 1f; 1:"), (1, "cbnz x5, 1f; nop; 1:"), (1, "str x9, [x1]")], setup=DICE, each=1)


experiment("far_near", "The same, close to where it stops being seen", xs={"P": [f"{how}, {n}" for n in range(88, 141, 4) for how in ("random", "steady")], "E": [f"{how}, {n}" for n in range(40, 85, 4) for how in ("random", "steady")]},
           find="table", x="jumps between", y="cycles a turn", cycles=6_000_000, rounds=4, samples=5)(seen_from)


def guessed(x, more=""):
    """A branch on the top bit of a random number that is worked out on the spot, or on a bit that is always 0. In between it goes through so many adds."""
    w, k = x.split(", ")
    turn = "; ".join(["madd x9, x9, x10, x11", f"lsr x5, {'x9' if w == 'random' else 'x12'}, #63", *["add x5, x5, #0"] * int(k.split()[0]), *([more] if more else []), "cbnz x5, 1f; add x13, x13, #1; 1:"])
    return straight([(64, turn), (1, "str x9, [x1]")], setup=DICE, each=64)


@experiment("guess_late", "A branch on a random bit and on a steady one, by how many adds the bit goes through first", xs=GUESS, find="table", x="the bit, and adds before the branch", y="cycles a turn", cycles=1_000_000, rounds=9)
def _(x):
    return guessed(x)


GUESS_CHAIN = [f"{w}, {k} adds" for w in ("random", "steady") for k in (0, 8)]


@experiment("guess_chain", "The same where each turn's number waits for the last turn's bit, so nothing runs ahead", xs=GUESS_CHAIN, find="table", x="the bit, and adds before the branch", y="cycles a turn", cycles=1_000_000, rounds=9)
def _(x):
    return guessed(x, "add x9, x9, x5; sub x9, x9, x5")


def main(args):
    what, names = (args[0] if args else "list"), [a for i, a in enumerate(args[1:]) if not a.startswith("--") and not args[i].startswith(("--cores", "--seconds"))]
    opt = lambda k, d: args[args.index(k) + 1] if k in args else d  # noqa: E731
    if what == "show":
        for n in names:
            show(n)
        return 0
    if what == "write":
        import importlib.util
        spec = importlib.util.spec_from_file_location("core_m3", HERE / "write_mac.py")
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        return mod.main()
    f, all_ = kept()
    if what == "list":
        for n, e in EXPERIMENTS.items():
            print(f"{n:<14}{e['title']:<60}" + "  ".join(f"{c}: {all_[f'{n} {c}']['at'] or 'done'}" for c in "PE" if f"{n} {c}" in all_))
        return 0
    names = [n for n in EXPERIMENTS if not names or n in names or any(n.startswith(x[:-1]) for x in names if x.endswith("*"))]
    end, left = time.time() + float(opt("--seconds", "50")), 0
    for n in names:
        for core in opt("--cores", "PE"):
            key = f"{n} {core}"
            if key in all_ and "--again" not in args:
                continue
            if time.time() > end:
                left += 1
                continue
            start = time.time()
            got = measure(n, core)
            if got["points"]:
                _, all_ = kept()
                all_[key] = got
                save(f, all_)
            print(f"{key}: {len(got['points'])} points, {got['at'] or ''} {time.time() - start:.1f} s", flush=True)
    print(f"{left} left" if left else "all done")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
