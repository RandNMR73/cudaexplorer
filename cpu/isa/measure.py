"""Measures ARM instructions on this Mac: latency from each input to each output, how many start a cycle, and micro-operations.

    python3 explorer.py isa --measure              every form this chip can run, 2 to 3 minutes; writes data/timing/CHIP.json
    python3 explorer.py isa --measure fmla ldr     only these, printed

How each number is made (docs/CPU_ATLAS.md has the reasons):
  latency     copies in a row, each one's output feeding the next one's input. Where an output can't feed an input directly, a second
              instruction joins them. If that one's own latency is known (add and cset take 1), it is taken off; if not
              (moving between register files), only "at most" is claimed.
  throughput  copies that don't depend on each other, over rotating registers
  micro-ops   how much of the front of the core one copy takes, from how much it slows a run of no-ops
Every loop is timed several times. The smallest counts, since anything else on the Mac only adds. The whole run is then done again, and only
numbers that two runs agree on are kept.
"""
from __future__ import annotations

import datetime
import json
import math
import re
import statistics
import subprocess
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
LLVM = Path("/opt/homebrew/opt/llvm/bin")
SAMPLES = 7
METHOD = 2                     # raise it when a change here changes the numbers
WIDTH_NOPS = (180, 540)
STEADY = 0.04                  # the middle sample within 4% of the smallest
REG = re.compile(r"(?<![\w.#])([xwvqdshb])(\d+)(?=[\W_]|$)")
FILE = {**dict.fromkeys("xw", "r"), **dict.fromkeys("vqdshb", "v")}
ZERO, THREE, MEM, CONST = 19, 20, 28, 27          # registers `enter` fills: 0, 3, the memory and the constants (x22-x25 are 0 too, x21 is 3)

# Left alone on purpose, with the reason a person reads.
SKIP = [
    (r"^(b|bl|blr|br|ret|cbn?z|tbn?z|b\.\w+|bc\.\w+|cb\w+|(bl?|e)?ra[ab]z?|bra[ab]z?|blra[ab]z?|reta[ab].*|eret.*)$", "it jumps, so a straight run of copies can't time it"),
    (r"^(svc|hvc|smc|brk|hlt|udf|dcps\d|drps|wfet?|wfit?|wf[ei]|sys|sysl|sysp|msrr?|mrrs|yield|hint|hinte|tenter|texit|smstart)$", "it calls the system, waits or changes how the core runs"),
    (r"^mrs$", "its cost depends on which system register it reads"),
    (r"^(aut|ldra[ab])", "it traps unless the pointer was signed first"),
    (r"^(stl?xr|stl?xp)", "it stores only after a matching load, so a run of copies times the failure"),
]


class Unmeasurable(Exception):
    pass


def groups(form):
    """The registers of the example, by operand: {(file, number): what it is}. Tied operands are one."""
    text, out = form["text"], {}
    inside = {(FILE[m[1]], int(m[2])) for part in re.findall(r"\[([^\]]*)\]", text) for m in REG.finditer(part)}
    first = {}
    for part in re.findall(r"\[([^\]]*)\]", text):
        m = REG.search(part)
        if m:
            first[(FILE[m[1]], int(m[2]))] = True
    for op in form["ops"]:
        name = op.get("is")
        if not isinstance(name, str):
            continue
        got = re.findall(r"([A-Z])(\d+)", name)
        if not got:
            if re.search(r"SP|ZR", name):
                raise Unmeasurable("it uses the stack pointer or the zero register")
            continue
        file = "r" if got[0][0] in "XW" else "v"
        key = (file, int(got[0][1]))
        g = out.setdefault(key, {"file": file, "at": key[1], "size": len(got), "def": False, "use": False, "lo": "_lo" in op.get("class", ""),
                                 "even": "SeqPair" in op.get("class", ""), "addr": key in first, "index": key in inside and key not in first,
                                 "name": next((m[0] for m in REG.finditer(text) if FILE[m[1]] == file and int(m[2]) == key[1]), None)})
        g["lo"] |= "_lo" in op.get("class", "")
        g["def" if op.get("def") else "use"] = True
        g["early"] = g.get("early", False)
    if not all(g["name"] for g in out.values()):
        raise Unmeasurable("a register it uses isn't written in its text")
    return out


def variants(form):
    """The same form written in ways that can cost something else: without its shift, or as a plain mov. Each is a form of its own to measure,
    named after the first: ADDXrs:plain is add x0, x1, x2 and ADDXrs is add x0, x1, x2, lsl #1."""
    bits = {name: b for name, b, *_ in form.get("fields", [])}
    text, out = form["text"], []

    def clear(*names):
        w = form["word"]
        for b in (b for n in names for b in bits[n]):
            w &= ~(1 << b)
        return w

    def add(name, text, word, ops=form["ops"]):
        out.append({**form, "op": f"{form['op']}:{name}", "text": text, "plain": text, "word": word, "hex": word.to_bytes(4, "little").hex(), "ops": ops})
    if "amount" in bits and re.search(r"(lsl|xt\w) #1$", text):
        add("plain", re.sub(r"(, lsl)? #1$", "", text), clear("amount"))
    elif "extend" in bits and (m := re.search(r", sxtx #(\d)\]", text)):
        add("plain", text.replace(m[0], f", lsl #{m[1]}]" if m[1] != "0" else "]"), clear("extend", *(["scale"] if m[1] == "0" and "scale" in bits else [])))
    if form["op"] in ("ORRWrs", "ORRXrs"):
        r_ = form["op"][3].lower()
        add("mov", f"mov {r_}0, {r_}2", clear("amount", "Rn") | 31 << 5, [o for o in form["ops"] if o.get("is") != f"{r_.upper()}1"])
    if form["op"] in ("ORRv8i8", "ORRv16i8"):
        k = "8b" if form["op"][4:] == "8i8" else "16b"
        add("mov", f"mov v0.{k}, v1.{k}", clear("Rm") | 1 << 16, [o for o in form["ops"] if o.get("is") not in ("D2", "Q2")])
    return out


def render(form, gs, put):
    """The example with each operand's registers renumbered. put: operand -> first register."""
    to = {}
    for key, g in gs.items():
        for i in range(g["size"]):
            to[(g["file"], g["at"] + i)] = (put[key] + i) % 32
    text = form["text"]
    if form["wb"]:                                     # moving the pointer by 0 keeps it in place
        text = re.sub(r"(\], ?)#-?\d+$", r"\1#0", re.sub(r"#-?\d+(\]!)", r"#0\1", text))
    text = re.sub(r"(\[x\d+, #)\d*[13579]\]", r"\g<1>16]", text)      # an odd offset would time a misaligned access
    return REG.sub(lambda m: f"{m[1]}{to[(FILE[m[1]], int(m[2]))]}", text)


def constant(g, form):
    """The register `enter` filled that suits an input nobody is testing."""
    if g["file"] == "r":
        if g["addr"]:
            return MEM
        return 22 if form["memory"] or g["index"] else THREE
    return None


def fill(g, reg, hard=False):
    """Load the vector registers from reg up with ordinary numbers of the operand's own type."""
    kind = g["elem"]
    at = {"s": 0, "d": 16, "h": 32, "b": 48}[kind]
    if hard and kind != "b":
        at = {"s": 64, "d": 80, "h": 96}[kind]
    return [f"ldr q{reg + i}, [x{CONST}, #{at}]" for i in range(g["size"])]


def prepare(form):
    """What the tests need to know about a form, or why it can't be measured."""
    name = form["text"].split()[0]
    for rx, why in SKIP:
        if re.match(rx, name) or re.match(rx, form.get("plain", form["text"]).split()[0]):
            raise Unmeasurable(why)
    f = dict(form)
    f["memory"] = bool({"load", "store"} & set(form["is"])) or "[x" in form["text"]
    f["wb"] = bool(re.search(r"\]!|\], ?#", form["text"]))
    gs = groups(form)
    for g in gs.values():
        if g["file"] == "v":
            m = re.search(rf"\bv{g['at']}\.\d*([bhsdq])", form["text"])
            kind = m[1] if m else g["name"][0]
            g["elem"] = "d" if kind == "q" else kind
    return f, gs


def tests(form):
    """Every loop for one form: {kind, body, setup, copies, ...}. `less` is what the joining instructions are known to take."""
    f, gs = prepare(form)
    defs, uses = [k for k in gs if gs[k]["def"]], [k for k in gs if gs[k]["use"]]
    flags_in, flags_out = "NZCV" in form["reads"], "NZCV" in form["writes"]
    out = []

    def place(chain=()):
        """Registers for one copy: the chain's own first, the rest after. Returns put and the setup."""
        put, setup, free = {}, [], {"r": 0, "v": 0}
        for k in sorted(gs, key=lambda k: (k not in chain, -gs[k]["size"])):
            g = gs[k]
            c = None if k in chain or g["def"] else constant(g, f)
            if c is None:
                at = free[g["file"]]
                at += at % 2 if g["even"] else 0
                free[g["file"]] = at + g["size"]
                c = at
                if g["file"] == "v":
                    setup += fill(g, at)
                else:
                    setup += [f"mov x{at + i}, x{MEM if g['addr'] else 22 if f['memory'] else THREE}" for i in range(g["size"])]
            put[k] = c
        return put, setup, free

    def chain(kind, a, b, body, setup, less=0, exact=True, join=""):
        out.append({"kind": kind, "from": b, "to": a, "body": body, "setup": setup, "copies": 24, "less": less, "exact": exact, "join": join})

    named = lambda k: gs[k]["name"]  # noqa: E731
    for a in defs:
        A = gs[a]
        for b in uses:
            B = gs[b]
            if a == b:                                   # an operand that is read and written feeds itself
                put, setup, _ = place((a,))
                if A["addr"] and not f["wb"] and "x" not in f["text"].split("]")[-1]:
                    continue
                chain("latency", named(a), named(b), [render(form | f, gs, put)] * 24, setup)
                continue
            put, setup, free = place((a, b))
            reset = [] if not A["use"] else [f"mov x{put[a] + i}, x{MEM if A['addr'] else 22 if f['memory'] else THREE}" if A["file"] == "r" else f"mov v{put[a] + i}.16b, v31.16b" for i in range(A["size"])]
            if A["file"] == B["file"] and not B["addr"] and not B["index"] and not A["addr"] and not (B["def"] and B["use"]):
                if A["use"]:                              # alternate two registers, so that the read-and-written one starts afresh each time
                    if A["size"] > 1 or B["size"] > 1:
                        continue
                    one, two = render(f, gs, put), render(f, gs, {**put, a: put[b], b: put[a]})
                    other = reset[0].replace(f"x{put[a]},", f"x{put[b]},").replace(f"v{put[a]}.", f"v{put[b]}.")
                    chain("latency", named(a), named(b), [reset[0], one, other, two] * 12, setup + (fill({**A, "size": 1}, 31) if A["file"] == "v" else []))
                else:
                    same = {**put, a: put[b]}
                    chain("latency", named(a), named(b), [render(f, gs, same)] * 24, setup)
                continue
            # joined by a second instruction
            if A["addr"]:
                continue                                  # the moved pointer; its own chain above says enough
            line, d, u = render(f, gs, put), put[a], put[b]
            if B["def"] and B["use"] and not B["addr"]:
                continue
            if B["addr"] or B["index"]:                   # through memory: the loaded byte is the number of the next place (bench.c)
                if not f["memory"] or not {"load"} & set(form["is"]) or re.match(r"swp|cas|ld[us](min|max)|ldsmax", form["text"]):
                    continue                              # these can write over the ring
                shift = int((re.search(r"\[[^\]]*#(\d+)\]", f["text"]) or [0, 0])[1]) if B["index"] else 0
                back = [f"ubfiz x{u}, x{{0}}, #{6 - shift}, #8"] if B["index"] else ["ubfiz x17, x{0}, #6, #8", f"add x{u}, x{MEM}, x17"]
                known, words = len(back), "ubfiz" if B["index"] else "ubfiz and add"
                if A["file"] == "r":
                    chain("latency", named(a), named(b), [*reset, line, *(x.format(d) for x in back)] * 24, setup, known, True, words)
                else:
                    chain("latency", named(a), named(b), [*reset, line, f"fmov x17, d{d}", *(x.format(17) for x in back)] * 24, setup + (fill({**A, "size": 1}, 31) if reset else []), known + 1, False, "fmov, " + words)
            elif A["file"] == "v":
                chain("latency", named(a), named(b), [*reset, line, f"fmov x{u}, d{d}"] * 24, setup + (fill({**A, "size": 1}, 31) if reset else []), 1, False, "fmov")
            elif B["file"] == "v":
                chain("latency", named(a), named(b), [*reset, line, f"fmov d{u}, x{d}"] * 24, setup, 1, False, "fmov")
    if flags_out:
        for b in uses:
            if gs[b]["def"] or gs[b]["addr"] or flags_in:
                continue
            put, setup, _ = place((b,))
            line = render(f, gs, put)
            if gs[b]["file"] == "r":
                chain("latency", "flags", named(b), [line, f"cset x{put[b]}, ne"] * 24, setup, 1, True, "cset")
            else:
                chain("latency", "flags", named(b), [line, "cset x17, ne", f"fmov d{put[b]}, x17"] * 24, setup, 2, False, "cset and fmov")
    if flags_in:
        if flags_out:
            put, setup, _ = place()
            chain("latency", "flags", "flags", [render(f, gs, put)] * 24, setup)
        for a in defs:
            if gs[a]["use"]:
                continue
            put, setup, _ = place((a,))
            line = render(f, gs, put)
            if gs[a]["file"] == "r":
                chain("latency", named(a), "flags", [line, f"cmp x{put[a]}, #0"] * 24, setup, 1, True, "cmp")
            else:
                chain("latency", named(a), "flags", [line, f"fmov x17, d{put[a]}", "cmp x17, #0"] * 24, setup, 2, False, "fmov and cmp")

    # copies that don't wait for each other: outputs go round, inputs stay
    def spread(n):
        lines, setup, put = [], [], {}
        room = {"v": (8, 32), "r": (0, 16)}
        bases = [k for k in defs if gs[k]["addr"]]
        # atomics each get a line of their own, or they'd wait for one another
        apart = [k for k in gs if gs[k]["addr"] and k not in bases] if {"load", "store"} <= set(form["is"]) else []
        if bases or apart:
            room["r"] = (0, 8)
        v = 0
        for k, g in gs.items():
            if g["def"] or k in apart:
                continue
            c = constant(g, f)
            if c is None:
                c = v
                v += g["size"]
                setup += fill(g, c)
            put[k] = c
        if v > 8:
            raise Unmeasurable("it needs more registers than the method has")
        step = {file: max([sum(gs[k]["size"] + (gs[k]["size"] == 1 and gs[k]["even"]) for k in defs if gs[k]["file"] == file and k not in bases)], default=0) for file in "rv"}
        for i in range(n):
            took = {"r": 0, "v": 0}
            put.update({k: 8 + i % 8 for k in apart})
            for k in defs:
                g = gs[k]
                if k in bases:
                    put[k] = 8 + i % 4
                    continue
                lo, hi = room[g["file"]]
                turns = (hi - lo) // step[g["file"]]
                put[k] = lo + (i % turns) * step[g["file"]] + took[g["file"]]
                took[g["file"]] += g["size"]
            lines.append(render(f, gs, put))
        for k in defs:
            g = gs[k]
            if k in bases:
                setup += [f"mov x{8 + i}, x{MEM}" for i in range(4)]
            elif g["use"]:
                lo, hi = room[g["file"]]
                setup += [f"mov x{i}, x{22 if f['memory'] else THREE}" for i in range(lo, hi)] if g["file"] == "r" else [fill({**g, "size": 1}, i)[0] for i in range(lo, hi)]
        if apart:
            setup += [f"add x{8 + i}, x{MEM}, #{i * 256}" for i in range(8)]
        return lines, setup
    if form["op"].endswith(":mov"):                   # a chain of mov x0, x0 says nothing about moving a value along
        out = []
    lines, setup = spread(96)
    out.append({"kind": "throughput", "body": lines, "setup": setup, "copies": 96})
    tied = [k for k in defs if gs[k]["use"] and not gs[k]["addr"]]
    if tied:        # the same, but each output's old value replaced first, so that no copy waits for one a turn before. The quicker of the two counts
        fresh = []
        for line in lines:
            m = REG.findall(line)
            old = REG.findall(form["text"])
            for k in tied:
                g = gs[k]
                at = next(int(n) for (a, n), (b, o) in zip(m, old) if FILE[b] == g["file"] and int(o) == g["at"])
                fresh += [f"mov x{at + i}, x{22 if f['memory'] else THREE}" if g["file"] == "r" else f"mov v{at + i}.16b, v7.16b" for i in range(g["size"])]
            fresh.append(line)
        out.append({"kind": "throughput", "body": fresh, "setup": setup + [x for k in tied if gs[k]["file"] == "v" for x in fill({**gs[k], "size": 1}, 7)], "copies": 96})
    lines, setup = spread(12)
    out.append({"kind": "uops", "lines": lines, "setup": setup, "copies": 12})
    even = next(t for t in out if t["kind"] == "throughput")
    # a divider can be quicker with easy numbers, so ask again with hard ones
    if re.match(r"f?(div|sqrt)|[su]div", form["text"].split()[0]):
        hard = [x.replace("#0]", "#64]").replace("#16]", "#80]").replace("#32]", "#96]") for x in even["setup"]]
        body = even["body"]
        if form["text"][1:4] == "div":
            hard, body = [*hard, "mov x26, #0x7fff000000000000", "movk x26, #0x1234", "mov x21, #0x1235"], [re.sub(rf"([xw]){THREE}, \1{THREE}", r"\g<1>26, \g<1>21", x) for x in body]
        out.append({"kind": "throughput", "data": "hard", "body": body, "setup": hard, "copies": 96})
        for t in [t for t in out if t["kind"] == "latency"]:
            setup = [x.replace("#0]", "#64]").replace("#16]", "#80]").replace("#32]", "#96]") for x in t["setup"]]
            line = t["body"][0]
            regs = REG.findall(line)
            d, s = regs[0], next(r for r in regs[1:] if r == regs[0]) if regs[0] in regs[1:] else regs[1]
            # d = op(s): blank the result, put the hard number back, go again. Each step's latency is known
            if d[0] in "xw":
                other = [r for r in regs[1:] if r != regs[0]]
                second = regs[1] == regs[0]
                hardreg = "x26" if second else "x21"
                body = [line, f"and x{d[1]}, x{d[1]}, x24", f"orr x{d[1]}, x{d[1]}, {hardreg}"] * 24
                body = [re.sub(rf"([xw]){THREE}\b", rf"\g<1>{21 if second else 26}", x) for x in body]
                out.append({**t, "data": "hard", "body": body, "setup": ["mov x26, #0x7fff000000000000", "movk x26, #0x1234", "mov x21, #0x1235", f"mov x{d[1]}, {hardreg}"], "less": 2})
            else:
                n = d[1]
                src = next((x for x in setup if x.startswith("ldr q")), None)
                body = [line, f"and v{n}.16b, v{n}.16b, v30.16b", f"orr v{n}.16b, v{n}.16b, v31.16b"] * 24
                out.append({**t, "data": "hard", "body": body, "setup": [*setup, "movi v30.2d, #0", re.sub(r"q\d+", "q31", src)], "less": "2vand"})
    return out


ENTER = """
.globl _enter
.p2align 4
_enter:
  stp x29, x30, [sp, #-176]!
  stp x19, x20, [sp, #16]
  stp x21, x22, [sp, #32]
  stp x23, x24, [sp, #48]
  stp x25, x26, [sp, #64]
  stp x27, x28, [sp, #80]
  stp d8, d9, [sp, #96]
  stp d10, d11, [sp, #112]
  stp d12, d13, [sp, #128]
  stp d14, d15, [sp, #144]
  mov x17, x0
  mov x16, x1
  mov x28, x2
  mov x27, x3
  mov x19, #0
  mov x20, #3
  mov x21, #3
  mov x22, #0
  mov x23, #0
  mov x24, #0
  mov x25, #0
  cmp x19, #0
  blr x17
  ldp x19, x20, [sp, #16]
  ldp x21, x22, [sp, #32]
  ldp x23, x24, [sp, #48]
  ldp x25, x26, [sp, #64]
  ldp x27, x28, [sp, #80]
  ldp d8, d9, [sp, #96]
  ldp d10, d11, [sp, #112]
  ldp d12, d13, [sp, #128]
  ldp d14, d15, [sp, #144]
  ldp x29, x30, [sp], #176
  ret
.globl _nothing
.p2align 4
_nothing:
  ret
"""


def assembly(loops):
    out = [".text", ENTER]
    for i, (setup, body) in enumerate(loops):
        out += [".p2align 6", f"L{i}:", *("  " + x for x in setup), ".p2align 5", "1:", *("  " + x for x in body), "  sub x16, x16, #1", "  cbnz x16, 1b", "  ret"]
    out += [".section __DATA,__const", ".globl _loops", ".p2align 3", "_loops:", *(f"  .quad L{i}" for i in range(len(loops)))]
    return "\n".join(out) + "\n"


def busy():
    """Whether another run that times this Mac is under way: Python itself running check.py, not a shell or a queue that will start it later."""
    said = subprocess.run(["ps", "-axwwo", "command="], capture_output=True, text=True).stdout
    return any(re.match(r"\S*python\S* (?:(?!\.py\b).)*\bcheck\.py\b.* --grade\b", x, re.I) for x in said.splitlines())


def wait(limit=1800):
    start = time.time()
    while busy():
        if time.time() - start > limit:
            raise SystemExit("Another program has been timing this Mac for half an hour, so nothing was measured.")
        time.sleep(5)


def run(loops, cores="PE", samples=SAMPLES, batch=400, say=None):
    """[{core: [cycles of one pass, ...] or the signal's number}] for each (setup, body)."""
    got = [{} for _ in loops]
    with tempfile.TemporaryDirectory(prefix="isa-") as tmp:
        Path(tmp, "loops.s").write_text(assembly(loops))
        r = subprocess.run([str(LLVM / "llvm-mc"), "-triple=arm64-apple-macosx13", "-mattr=+all", "-filetype=obj", f"{tmp}/loops.s", "-o", f"{tmp}/loops.o"], capture_output=True, text=True, timeout=120)
        if not r.returncode:
            r = subprocess.run(["clang", "-O2", "-w", str(HERE / "bench.c"), f"{tmp}/loops.o", "-o", f"{tmp}/bench"], capture_output=True, text=True, timeout=120)
        if r.returncode:
            raise SystemExit("The loops didn't assemble:\n" + r.stderr[:2000])
        for at in range(0, len(loops), batch):
            for core in cores:
                wait()
                out = subprocess.run([f"{tmp}/bench", core, str(at), str(min(at + batch, len(loops))), str(samples)], capture_output=True, text=True, timeout=600)
                for line in out.stdout.splitlines():
                    p = line.split()
                    got[int(p[0])][core] = -int(p[2]) if p[1:2] == ["signal"] else [float(x) for x in p[1:]]
            if say:
                say(min(at + batch, len(loops)), len(loops))
    return got


def steady(samples):
    """At least four samples, from any round, within 4% of the smallest."""
    return isinstance(samples, list) and len(samples) >= 4 and min(samples) > 0 and sum(x <= min(samples) * (1 + STEADY) for x in samples) >= 4


def cost(samples, copies, less=0):
    """[cycles for one copy, how far the middle sample was from the smallest], or None when it wasn't steady."""
    if not steady(samples):
        return None
    low = min(samples)
    return [round(low / copies - less, 3), round((statistics.median(samples) - low) / low, 3)]


def rounds(loops, cores, say, name, most=6):
    """run(), then again for the loops that weren't steady, keeping every sample."""
    got = run(loops, cores, say=lambda a, b: say(f"  {name}: {a} of {b} loops"))
    for turn in range(most - 1):
        for c in cores:
            again = [i for i, g in enumerate(got) if isinstance(g.get(c, []), list) and not steady(g.get(c, []))]
            if again:
                for i, g in zip(again, run([loops[i] for i in again], c)):
                    if isinstance(g.get(c), list):
                        got[i][c] = got[i].get(c, []) + g[c]
        if not any(isinstance(g.get(c, []), list) and not steady(g.get(c, [])) for g in got for c in cores):
            break
    return got


def measure(forms, cores="PE", say=print):
    """{opcode: {lat, each, uops} or {why}} for these forms, and the chip's widths."""
    out, jobs = {}, []
    for form in forms:
        try:
            jobs += [(form["op"], t) for t in tests(form)]
            out[form["op"]] = {"lat": [], "each": {}, "uops": {}}
        except Unmeasurable as err:
            out[form["op"]] = {"why": str(err)}
    first = [(op, t) for op, t in jobs if t["kind"] != "uops"]
    extra = [([], ["nop"] * n) for n in WIDTH_NOPS] + [([], ["and v0.16b, v0.16b, v1.16b"] * 24)]
    got = rounds([(t["setup"], t["body"]) for _, t in first] + extra, cores, say, "latency and throughput")
    width = {c: round((WIDTH_NOPS[1] - WIDTH_NOPS[0]) / (min(got[-2][c]) - min(got[-3][c])), 2) for c in cores}
    vand = {c: min(got[-1][c]) / 24 for c in cores}
    unsteady = 0
    for (op, t), g in zip(first, got):
        mine = out[op]
        value = {}
        for c in cores:
            if isinstance(g.get(c), int):
                mine["signal"] = -g[c]
                continue
            v = cost(g.get(c), t["copies"], 2 * vand[c] if t.get("less") == "2vand" else t.get("less", 0) if t["kind"] == "latency" else 0)
            if v:
                value[c] = v
            else:
                unsteady += 1
        if not value:
            continue
        if t["kind"] == "throughput":
            keep = mine.setdefault("hard" if t.get("data") else "each", {})
            for c, v in value.items():
                keep[c] = min(keep.get(c, v), v)
        else:
            mine["lat"].append({"from": t["from"], "to": t["to"], **value, **({"with": t["join"]} if t["join"] else {}), **({} if t["exact"] else {"atmost": True}), **({"data": "hard"} if t.get("data") else {})})
    # micro-operations: one copy among so many no-ops that only the front of the core is busy
    second = []
    for op, t in jobs:
        if t["kind"] != "uops" or not out[op]["each"]:
            continue
        for c in cores:
            each = out[op]["each"].get(c, [99])[0]
            pad = max(16, math.ceil(each * width[c]) + 8)
            if pad > 120:
                continue
            for n in (pad, pad + 24):
                second.append((op, c, n, (t["setup"], [y for x in t["lines"] for y in [x] + ["nop"] * n])))
    flat = {c: [x for x in second if x[1] == c] for c in cores}
    for c in cores:
        pads = sorted({n for _, _, n, _ in flat[c]})
        got = rounds([x[3] for x in flat[c]] + [([], ["nop"] * (12 * (n + 1))) for n in pads], c, say, f"micro-operations on {c}", 4)
        plain = {n: min(g[c]) / 12 for n, g in zip(pads, got[len(flat[c]):])}
        both = {}
        for (op, _, n, _), g in zip(flat[c], got):
            v = cost(g.get(c), 12)
            if v:
                both.setdefault(op, []).append(1 + (v[0] - plain[n]) * width[c])
        for op, v in both.items():
            if len(v) == 2 and abs(v[0] - v[1]) < 0.4 and abs(sum(v) / 2 - round(sum(v) / 2)) < 0.25:
                out[op]["uops"][c] = round(sum(v) / 2)
    for op, mine in out.items():
        if mine.get("signal") and not mine["each"]:
            out[op] = {"why": {4: "the chip refused it as an illegal instruction"}.get(mine["signal"], f"it stopped with signal {mine['signal']}")}
        elif "why" not in mine and not mine["each"] and not mine["lat"]:
            out[op] = {"why": "its time didn't settle"}
        mine.pop("signal", None)
    return {"width": width, "unsteady": unsteady, "forms": out}


# ---------------------------------------------------------------- what this Mac has

def sysctl(name):
    return subprocess.run(["sysctl", "-n", name], capture_output=True, text=True).stdout.strip()


def chip():
    return sysctl("machdep.cpu.brand_string") or "unknown"


def slug(name):
    return re.sub(r"\W+", "_", name.lower()).strip("_")


# LLVM's name of an extension -> Apple's name for the same thing. An extension that is missing here is taken as absent.
APPLE = {"neon": "AdvSIMD", "fp-armv8": "floatingpoint", "fullfp16": "FEAT_FP16", "lse": "FEAT_LSE", "lse2": "FEAT_LSE2", "pauth": "FEAT_PAuth", "frint3264": "FEAT_FRINTTS", "rdm": "FEAT_RDM", "fp16fml": "FEAT_FHM", "rcpc": "FEAT_LRCPC", "rcpc-immo": "FEAT_LRCPC2", "bf16": "FEAT_BF16", "sha2": "FEAT_SHA256",
         "i8mm": "FEAT_I8MM", "sha3": "FEAT_SHA3", "dotprod": "FEAT_DotProd", "crc": "FEAT_CRC32", "fcma": "FEAT_FCMA", "aes": "FEAT_AES", "flagm": "FEAT_FlagM", "altnzcv": "FEAT_FlagM2", "jsconv": "FEAT_JSCVT", "sb": "FEAT_SB", "sme": "FEAT_SME", "sme2": "FEAT_SME2", "sme2p1": "FEAT_SME2p1", "sme-f64f64": "FEAT_SME_F64F64", "sme-i16i64": "FEAT_SME_I16I64",
         "cssc": "FEAT_CSSC", "hbc": "FEAT_HBC", "wfxt": "FEAT_WFxT", "mte": "FEAT_MTE", "mops": "FEAT_MOPS", "rcpc3": "FEAT_LRCPC3", "cmpbr": "FEAT_CMPBR", "fp8": "FEAT_FP8"}
ALWAYS = {"lor"}               # every ARMv8.1 core has it, and Apple gives it no name


def has():
    """The extensions this Mac's chip has, in LLVM's names, as macOS reports them. Empty when this isn't an ARM Mac."""
    said = subprocess.run(["sysctl", "hw.optional"], capture_output=True, text=True).stdout
    on = {m[1] for m in re.finditer(r"^hw\.optional\.(?:arm\.)?(\S+): 1$", said, re.M)}
    if "arm64" not in on:
        return set()
    return {k for k, v in APPLE.items() if v in on} | ALWAYS


def runs(form, have):
    """Whether a chip with these extensions runs the form. Each entry of `ext` must hold; a list needs just one of its names."""
    def one(x):
        return all(part in have for part in x.split("+"))
    return all(any(one(y) for y in x) if isinstance(x, list) else one(x) for x in form["ext"])


# ---------------------------------------------------------------- the saved file

def save(got, forms, path):
    git = subprocess.run(["git", "-C", str(HERE), "rev-parse", "--short", "HEAD"], capture_output=True, text=True).stdout.strip()
    llvm = subprocess.run([str(LLVM / "llvm-mc"), "--version"], capture_output=True, text=True).stdout
    out = {"chip": chip(), "os": "macOS " + subprocess.run(["sw_vers", "-productVersion"], capture_output=True, text=True).stdout.strip(), "date": datetime.date.today().isoformat(), "method": METHOD, "commit": git, "llvm": re.search(r"version (\S+)", llvm)[1],
           "samples": SAMPLES, "again": "python3 explorer.py isa --measure", "width": got["width"], "unsteady": got["unsteady"], "forms": got["forms"]}
    path.parent.mkdir(parents=True, exist_ok=True)
    lines = [f" {json.dumps(k)}:{json.dumps(v, separators=(',', ':'))}" for k, v in sorted(out.pop("forms").items())]
    path.write_text(json.dumps(out, indent=1)[:-2] + ',\n "forms":{\n' + ",\n".join(lines) + "\n}}\n")       # a line a form, so that a diff can be read
    return path


# ---------------------------------------------------------------- is it right?

# Instructions whose cost perf/backends/cpu/calibrate.c also measured, in another way and by another author.
KNOWN = [("ADDXri", "lat", "int"), ("MADDXrrr", "lat", "mul"), ("FADDDrr", "lat", "fadd"), ("FMULDrr", "lat", "fmul"), ("FMADDDrrr", "lat", "fma"), ("ADDv4i32", "lat", "vint"), ("FDIVDrr", "lat", "fdiv64"), ("FDIVSrr", "lat", "fdiv32"), ("FSQRTDr", "lat", "fsqrt"), ("SDIVXr", "lat", "sdiv"), ("LDRXui", "lat", "load"),
         ("ADDXri", "each", "int"), ("FADDDrr", "each", "fp"), ("LDRXui", "each", "load"), ("STRXui", "each", "store"), ("FDIVDrr", "each", "fdiv"), ("SDIVXr", "each", "sdiv")]
NEAR = 0.12


def against(forms, costs, core="P"):
    """[[form, what, ours, theirs, near enough]] for every cost that both programs measured."""
    out = []
    for op, what, key in KNOWN:
        f = forms.get(op, {})
        if what == "lat":
            got = [x[core][0] for x in f.get("lat", []) if core in x and not x.get("atmost") and x.get("data") != "hard"]
            ours, theirs = max(got) if got else None, costs["lat"][key]
        else:
            each = f.get("each", {}).get(core)
            ours, theirs = each[0] if each else None, 1 / costs["ports"][key]
        out.append([op, what, ours, round(theirs, 3), ours is not None and abs(ours - theirs) <= max(NEAR * theirs, 0.015)])
    return out


def far(a, b):
    """Whether two measurements of the same thing differ by more than their own spread explains."""
    return abs(a[0] - b[0]) > max(0.1 * max(a[0], b[0]), 0.02)


def numbers(form):
    """Every number of one form's measurement: {what it is: [cycles, spread]}."""
    out = {("each", c): v for c, v in form.get("each", {}).items()} | {("hard", c): v for c, v in form.get("hard", {}).items()}
    for x in form.get("lat", []):
        for c in "PE":
            if c in x:
                out[f"latency {x['from']} to {x['to']}" + (" (hard numbers)" if x.get("data") else ""), c] = x[c]
    return out


def compare(old, new):
    """[[form, what, core, old, new]] where two measurements differ."""
    out = []
    for op, n in new.items():
        a, b = numbers(old.get(op, {})), numbers(n)
        out += [[op, "cycles each" if k[0] == "each" else k[0], k[1], a[k][0], b[k][0]] for k in b if k in a and far(a[k], b[k])]
    return out


def settled(forms, cores="PE", say=print):
    """measure() twice, and a third time where the two disagree. A number that no two runs agree on is dropped and named in `unsure`."""
    a, b = measure(forms, cores, say), measure(forms, cores, say)
    moved = {op for op, *_ in compare(a["forms"], b["forms"])} | {op for op in b["forms"] if set(numbers(a["forms"][op])) != set(numbers(b["forms"][op]))}
    c = measure([f for f in forms if f["op"] in moved], cores, say)["forms"] if moved else {}
    for op, mine in b["forms"].items():
        runs_ = [x for x in (a["forms"][op], mine, c.get(op)) if x]
        have = [numbers(x) for x in runs_]
        best = {}
        for k in {k for h in have for k in h}:
            vals = sorted((h[k] for h in have if k in h), key=lambda v: v[0])
            pair = next(([x, y] for x, y in zip(vals, vals[1:]) if not far(x, y)), None)
            if pair:
                best[k] = [pair[0][0], round(max((pair[1][0] - pair[0][0]) / pair[0][0] if pair[0][0] > 0 else 0, pair[0][1]), 3)]
        unsure = {k for h in have for k in h} - set(best)
        full = max(runs_, key=lambda x: len(numbers(x)))
        if "why" in full:
            continue
        lat = []
        for x in full["lat"]:
            what = f"latency {x['from']} to {x['to']}" + (" (hard numbers)" if x.get("data") else "")
            now = {n: v for n, v in x.items() if n not in "PE"} | {n: best[what, n] for n in "PE" if (what, n) in best}
            if "P" in now or "E" in now:
                lat.append(now)
        uops = {n: v for n in cores for v in [next((x["uops"][n] for x in runs_ if n in x.get("uops", {})), None)] if v and len({x["uops"][n] for x in runs_ if n in x.get("uops", {})}) == 1}
        new = {"lat": lat, "each": {n: best["each", n] for n in "PE" if ("each", n) in best}, "uops": uops}
        hard = {n: best["hard", n] for n in "PE" if ("hard", n) in best}
        if hard:
            new["hard"] = hard
        if unsure:
            new["unsure"] = sorted(f"{'cycles each' if k == 'each' else k} on {n}" for k, n in unsure)
        b["forms"][op] = new if lat or new["each"] else {"why": "its time didn't settle"}
    b["unsteady"] = sum(len(x.get("unsure", [])) for x in b["forms"].values())
    return b
