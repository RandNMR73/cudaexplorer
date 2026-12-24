"""The tiny accelerator's assembler, and a plain model of what a program should compute, to check the hardware's answer against.

    # or ; starts a comment, and // divides
    .param n 64                 a number the command line can change with --set n=128
    .cores 2                    how many cores start (--threads changes it)
    .data 0 n ramp              rows of main memory before the start: ramp, const V, or random SEED LOW HIGH (exclusive)
    .out 4000 1                 which rows of main memory are the answer, so two versions can be compared
    .func NAME                  a program. A file may hold several
      li x1, n*2                scalar registers x0 to x15; x0 is always 0. An address counts rows of 8 words
      loop x1 ... endloop       a hardware loop, at most two deep
      vld v1, 4(x2)             a scratchpad row; (x2)+1 adds 1 to x2 afterwards. mld and mst do the same in main memory
      vadd? v1, v2, v3          the ? runs it only in the lanes that vmask chose
      dma.in x1, x2, x3         copy x3 rows to scratchpad row x1 from main memory row x2, while the program goes on; dma.wait waits for it
"""
from __future__ import annotations

import ast
import operator
import random
import re
from pathlib import Path

LANES, MEM_ROWS, SPM_ROWS = 8, 8192, 1024
# name -> (number, operands). d, a, b are registers, i a number, t a label, @ an address: (x) offset or increment
OPS = {"nop": (0, ""), "li": (1, "xd i"), "addi": (2, "xd xa i"), "add": (3, "xd xa xb"), "bne": (4, "xa xb t"), "loop": (5, "xa"), "halt": (6, ""),
       "barrier": (7, ""), "core": (8, "xd"), "vadd": (9, "vd va vb"), "vsub": (10, "vd va vb"), "vand": (11, "vd va vb"), "vxor": (12, "vd va vb"),
       "vmax": (13, "vd va vb"), "vmin": (14, "vd va vb"), "vshr": (15, "vd va i"), "vlt": (16, "vd va vb"), "vsel": (17, "vd va vb"),
       "vmov": (18, "vd xa"), "vmask": (19, "va"), "vmul": (20, "vd va vb"), "vmac": (21, "vd va vb"), "vred": (22, "xd va"), "vdiv": (23, "vd va vb"),
       "vld": (24, "vd @"), "vst": (26, "vd @"), "mld": (28, "vd @"), "mst": (30, "vd @"), "dma.in": (32, "xd xa xb"), "dma.out": (33, "xd xa xb"),
       "dma.wait": (34, "")}
NAMES = {n: k for k, (n, _) in OPS.items()}
MATH = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul, ast.FloorDiv: operator.floordiv, ast.Mod: operator.mod,
        ast.LShift: operator.lshift, ast.RShift: operator.rshift}


class Mistake(ValueError):
    """Something wrong in the program, with its line."""


def number(text, names, where):
    def go(n):
        if isinstance(n, ast.Constant) and isinstance(n.value, int):
            return n.value
        if isinstance(n, ast.Name) and n.id in names:
            return names[n.id]
        if isinstance(n, ast.UnaryOp) and isinstance(n.op, ast.USub):
            return -go(n.operand)
        if isinstance(n, ast.BinOp) and type(n.op) in MATH:
            return MATH[type(n.op)](go(n.left), go(n.right))
        raise Mistake(f"{where}: {text!r} is not a number here. Names: {', '.join(names) or 'none'}.")
    try:
        return go(ast.parse(text.strip(), mode="eval").body)
    except (SyntaxError, ZeroDivisionError) as err:
        raise Mistake(f"{where}: {text!r} is not a number.") from err


def assemble(source, function=None, inputs=None, cores=None, name="program") -> dict:
    """{words, rows: [{pc, line, text}], mem, cores, params, function}"""
    inputs, names, rows, data, funcs, used, answer = dict(inputs or {}), {}, [], [], {}, 1, None
    lines = [(i, re.split(r"[#;]", s)[0].strip()) for i, s in enumerate(source.splitlines(), 1)]
    for i, s in lines:
        where = f"{name}:{i}"
        if s.startswith(".param"):
            p = s.split(None, 2)
            if len(p) != 3 or not p[1].isidentifier():
                raise Mistake(f"{where}: write .param NAME VALUE")
            names[p[1]] = inputs.pop(p[1]) if p[1] in inputs else number(p[2], names, where)
            if not isinstance(names[p[1]], int):
                raise Mistake(f"{p[1]} must be a whole number, not {names[p[1]]!r}.")
        elif s.startswith(".cores"):
            used = number(s[6:], names, where)
        elif s.startswith(".out"):
            answer = [number(t, names, where) for t in s.split()[1:]]
            if len(answer) != 2 or min(answer) < 0 or sum(answer) > MEM_ROWS:
                raise Mistake(f"{where}: write .out ROW COUNT, inside {MEM_ROWS} rows.")
        elif s.startswith(".data"):
            data.append((where, s.split()[1:]))
        elif s.startswith(".func"):
            if len(s.split()) != 2:
                raise Mistake(f"{where}: write .func NAME")
            rows = funcs.setdefault(s.split()[1], [])
        elif s.startswith("."):
            raise Mistake(f"{where}: {s.split()[0]} is unknown. There are .param, .cores, .data, .out and .func.")
        elif s:
            if not funcs:
                raise Mistake(f"{where}: put .func NAME before the first instruction.")
            rows.append((i, s))
    if inputs:
        raise Mistake(f"There is no .param {', '.join(inputs)} in {name}. It has: {', '.join(names) or 'none'}.")
    if not funcs:
        raise Mistake(f"{name} has no .func.")
    function = function or next(iter(funcs))
    if function not in funcs:
        raise LookupError(f"There is no function {function} in {name}. It has: {', '.join(funcs)}.")
    used = used if cores is None else cores
    if used not in (1, 2):
        raise Mistake(f"This accelerator has 2 cores, so {used} can't start.")

    out, labels, open_, todo = [], {}, [], []
    for i, s in funcs[function]:
        where = f"{name}:{i}"
        while (got := re.match(r"([A-Za-z_]\w*):\s*", s)):
            labels[got[1]] = len(out)
            s = s[got.end():]
        if not s:
            continue
        head, _, rest = s.partition(" ")
        if head == "endloop":
            if not open_:
                raise Mistake(f"{where}: endloop without a loop.")
            start = open_.pop()
            if len(out) - start < 2:
                raise Mistake(f"{where}: the loop is empty.")
            if out[-1]["loop_end"]:
                raise Mistake(f"{where}: two loops can't end on one instruction. Put a nop between them.")
            out[-1]["loop_end"] = True
            out[start]["word"] |= len(out) - 1
            continue
        masked, op = head.endswith("?"), head.rstrip("?")
        if op not in OPS:
            raise Mistake(f"{where}: there is no instruction {op}.")
        code, want = OPS[op]
        if masked and not 9 <= code < 32:
            raise Mistake(f"{where}: only vector instructions take a ?.")
        given = [a.strip() for a in rest.split(",")] if rest.strip() else []
        kinds = want.split()
        if len(given) != len(kinds):
            raise Mistake(f"{where}: {op} takes {len(kinds)} operands, not {len(given)}.")
        word = {"d": 0, "a": 0, "b": 0, "i": 0}
        for g, k in zip(given, kinds):
            if k[0] in "xv" and len(k) == 2:
                r = re.fullmatch(rf"{k[0]}(\d+)", g)
                if not r or int(r[1]) > 15:
                    raise Mistake(f"{where}: {g!r} should be a register {k[0]}0 to {k[0]}15.")
                word[k[1]] = int(r[1])
            elif k == "i":
                word["i"] = number(g, names, where)
            elif k == "t":
                todo.append((len(out), g, where))
            else:
                r = re.fullmatch(r"(.*)\(x(\d+)\)\s*(?:\+\s*(.+))?", g)
                if not r or int(r[2]) > 15 or r[1].strip() and r[3]:
                    raise Mistake(f"{where}: write an address as 4(x2), or (x2)+1 to move x2 on.")
                word["a"] = int(r[2])
                word["i"] = number(r[3] or r[1].strip() or "0", names, where)
                code += bool(r[3])
        more = 0
        if op == "li" and -8191 <= word["i"] <= 8190:                   # a larger number takes a second instruction
            more, word["i"] = word["i"] - max(-4096, min(4095, word["i"])), max(-4096, min(4095, word["i"]))
        if not -4096 <= word["i"] < 4096:
            raise Mistake(f"{where}: {word['i']} is outside -4096 to 4095.")
        if op == "loop":
            if len(open_) == 2:
                raise Mistake(f"{where}: hardware loops go two deep.")
            open_.append(len(out))
        elif open_ and op in ("bne", "halt"):
            raise Mistake(f"{where}: {op} can't be inside a hardware loop.")
        out.append({"word": code << 26 | word["d"] << 22 | word["a"] << 18 | word["b"] << 14 | masked << 13 | word["i"] & 0x1FFF,
                    "line": i, "text": " ".join(s.split()), "loop_end": False})
        if more:
            out.append({"word": OPS["addi"][0] << 26 | word["d"] << 22 | word["d"] << 18 | more & 0x1FFF, "line": i,
                        "text": f"addi x{word['d']}, x{word['d']}, {more}", "loop_end": False})
    if open_:
        raise Mistake(f"{name}:{out[open_[-1]]['line']}: this loop has no endloop.")
    if not out or out[-1]["text"] != "halt":
        out.append({"word": OPS["halt"][0] << 26, "line": funcs[function][-1][0] if funcs[function] else 1, "text": "halt", "loop_end": False})
    for at, label, where in todo:
        if label not in labels:
            raise Mistake(f"{where}: there is no label {label}.")
        out[at]["word"] |= labels[label]
    if len(out) > 1024:
        raise Mistake(f"{name}: {len(out)} instructions; the accelerator holds 1024.")

    mem = [0] * (MEM_ROWS * LANES)
    for where, d in data:
        if len(d) < 3 or d[2] not in ("ramp", "const", "random") or len(d) != {"ramp": 3, "const": 4, "random": 6}[d[2]]:
            raise Mistake(f"{where}: write .data ROW COUNT, then ramp, const V, or random SEED LOW HIGH.")
        at, count, *v = (number(t, names, where) for t in d[:2] + d[3:])
        if at < 0 or count < 0 or at + count > MEM_ROWS:
            raise Mistake(f"{where}: rows {at} to {at + count} don't fit in {MEM_ROWS}.")
        rng = random.Random(v[0]) if d[2] == "random" else None
        for k in range(count * LANES):
            mem[at * LANES + k] = (k if d[2] == "ramp" else v[0] if d[2] == "const" else rng.randrange(v[1], v[2])) & 0xFFFFFFFF
    return {"words": [r["word"] for r in out], "rows": [{"pc": n, "line": r["line"], "text": r["text"]} for n, r in enumerate(out)],
            "mem": mem, "cores": used, "params": names, "function": function, "out": answer}


def signed(v):
    return v - (1 << 32) if v & 0x80000000 else v


def model(p, most=5_000_000) -> dict:
    """Run a program one instruction at a time with no hardware in it: {mem, steps}. Cores take turns between barriers."""
    mem, steps, M = list(p["mem"]), 0, 0xFFFFFFFF

    def one(cid):
        nonlocal steps
        x, v, spm, mask, pc, loops = [0] * 16, [[0] * LANES for _ in range(16)], [[0] * LANES for _ in range(SPM_ROWS)], [True] * LANES, 0, []
        two = {"vadd": lambda a, b: a + b, "vsub": lambda a, b: a - b, "vand": lambda a, b: a & b, "vxor": lambda a, b: a ^ b,
               "vmax": lambda a, b: a if signed(a) > signed(b) else b, "vmin": lambda a, b: a if signed(a) < signed(b) else b,
               "vlt": lambda a, b: signed(a) < signed(b), "vmul": lambda a, b: a * b,
               "vdiv": lambda a, b: -1 if b == 0 else int(abs(signed(a)) // abs(signed(b))) * (1 if (signed(a) < 0) == (signed(b) < 0) else -1)}
        while True:
            w = p["words"][pc] if pc < len(p["words"]) else 0
            code, d, a, b, m, i = w >> 26, w >> 22 & 15, w >> 18 & 15, w >> 14 & 15, w >> 13 & 1, w & 0x1FFF
            i -= (i & 0x1000) << 1
            step = code in (25, 27, 29, 31)
            op, at, nxt = NAMES[code - step], pc, pc + 1
            on = mask if m else [True] * LANES
            steps += 1
            if steps > most:
                raise Mistake(f"The program had not ended after {most:,} instructions.")

            def put(row):
                v[d] = [n & M if o else k for n, o, k in zip(row, on, v[d])]
            if op == "halt":
                return
            if op == "barrier":
                yield
            elif op == "li":
                x[d] = i & M
            elif op == "addi":
                x[d] = x[a] + i & M
            elif op == "add":
                x[d] = x[a] + x[b] & M
            elif op == "core":
                x[d] = cid
            elif op == "bne":
                nxt = i if x[a] != x[b] else nxt
            elif op == "loop":
                if x[a]:
                    loops.append([pc + 1, i, x[a]])
                else:
                    nxt = i + 1
            elif op in two:
                put([two[op](s, t) for s, t in zip(v[a], v[b])])
            elif op == "vshr":
                put([signed(s) >> (i & 31) for s in v[a]])
            elif op == "vsel":
                put([s if c else t for s, t, c in zip(v[a], v[b], mask)])
            elif op == "vmov":
                put([x[a] + i] * LANES)
            elif op == "vmask":
                new = [s != 0 for s in v[a]]
                mask = [n if o else k for n, o, k in zip(new, on, mask)]
            elif op == "vmac":
                put([k + s * t for k, s, t in zip(v[d], v[a], v[b])])
            elif op == "vred":
                x[d] = sum(s for s, o in zip(v[a], on) if o) & M
            elif op in ("vld", "vst", "mld", "mst"):
                r = (x[a] + (0 if step else i)) % (SPM_ROWS if op[0] == "v" else MEM_ROWS)
                if op == "vld":
                    put(spm[r])
                elif op == "mld":
                    put(mem[r * LANES:(r + 1) * LANES])
                elif op == "vst":
                    spm[r] = [n if o else k for n, o, k in zip(v[d], on, spm[r])]
                else:
                    mem[r * LANES:(r + 1) * LANES] = [n if o else k for n, o, k in zip(v[d], on, mem[r * LANES:(r + 1) * LANES])]
                if step:
                    x[a] = x[a] + i & M
            elif op in ("dma.in", "dma.out"):
                for k in range(x[b]):
                    if op == "dma.in":
                        r = (x[a] + k) % MEM_ROWS
                        spm[(x[d] + k) % SPM_ROWS] = mem[r * LANES:(r + 1) * LANES]
                    else:
                        r = (x[d] + k) % MEM_ROWS
                        mem[r * LANES:(r + 1) * LANES] = spm[(x[a] + k) % SPM_ROWS]
            if loops and at == loops[-1][1]:
                loops[-1][2] -= 1
                if loops[-1][2]:
                    nxt = loops[-1][0]
                else:
                    loops.pop()
            x[0] = 0
            pc = nxt
    alive = [one(c) for c in range(p["cores"])]
    while alive:
        alive = [c for c in alive if next(c, "end") != "end"]
    return {"mem": mem, "steps": steps}


def program(path, function, inputs, cores) -> dict:
    return assemble(Path(path).read_text(encoding="utf-8"), function, inputs, cores, Path(path).name)
