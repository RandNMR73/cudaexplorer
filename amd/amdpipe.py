"""Which issue slot and which unit each instruction of a kernel takes, and what could have gone at the same time.

The parts and the rules are the "pipeline" list of chips/<id>.json (core/FORMAT.md), with a source for each. The class of an instruction comes from its
name. Whether two vector instructions could have been one dual (VOPD) instruction is not worked out here: Clang's own assembler is asked, and it says
which rule forbids it. There are no times: how often each slot is needed bounds what a card can do, and says nothing of how close it comes.
"""
from __future__ import annotations

import json
import re
import subprocess
import sys
from pathlib import Path

import amdcore
import amdtrace

ROOT = Path(__file__).resolve().parents[1]
RDNA = ("gfx1100", "gfx1201")
Refused = amdcore.Refused
SLOTS = {"math": "iss_valu", "math64": "iss_valu", "mul": "iss_valu", "long": "iss_valu", "matrix": "iss_valu", "dual": "iss_vopd", "int": "iss_salu", "load": "iss_smem", "memory": "iss_vmem", "local": "iss_lds",
         "branch": "iss_branch", "message": "iss_branch", "export": "iss_export", "sync": "iss_internal", "wait": "iss_internal", "nop": "iss_internal"}
UNITS = {"math": "valu", "math64": "fp64", "mul": "imul", "long": "trans", "dual": "valu", "int": "salu", "load": "smem", "memory": "vmem_addr", "local": "lds", "branch": "branch", "message": "message",
         "export": "export", "sync": "barrier"}
BOUND = {c: "more only when this chip sends two vector instructions at once, which AMD says it sometimes does" for c in ("gfx942", "gfx950")}
SHARES = {"iss_vopd": "iss_valu"}                # a dual instruction goes out through the vector slot
WHY = (("one dst register must be even", "banks", "One result has to go to an even register and the other to an odd one."),
       ("src0 operands must use different", "banks", "Both read their first operand from the same register bank."),
       ("src1 operands must use different", "banks", "Both read their second operand from the same register bank."),
       ("src2 operands must use different", "banks", "Both read their third operand from the same register bank."),
       ("one unique literal", "literal", "A pair holds one constant, and these are two."),
       ("invalid operand (violates constant bus", "scalar", "Together they read more scalar registers than a pair may."),
       ("not supported on this GPU", "kind", "One of them can't be that half of a pair."), ("invalid VOPDY", "kind", "One of them is an operation that pairs don't have."), ("invalid instruction", "kind", "One of them is an operation that pairs don't have."))


def classes(op):
    """The classes of work of an instruction, by its name. A flat one is two: nobody knows before it runs whether its address is global or local."""
    k, o = amdcore.kind(op), amdcore.base(op)
    if o.startswith("v_dual_"):
        return ["dual"]
    if k == "wait":
        return ["nop" if o.startswith(("s_nop", "s_sleep")) else "wait"]
    if o.startswith("s_sendmsg"):
        return ["message"]
    if o.startswith("exp"):
        return ["export"]
    if o.startswith("flat_"):
        return ["memory", "local"]
    if o.startswith("ds_"):
        return ["sync" if k == "sync" else "local"]
    if k in ("vmem", "atomic", "scratch"):
        return ["memory"]
    if re.match(r"v_dot\d|v_nop$", o):
        return ["math"]
    if k in ("valu", "trans"):
        return ["mul" if re.match(r"v_(mul_(lo|hi)_|mad_[iu]64)", o) else "math64" if "_f64" in o and not re.match(r"v_(rcp|rsq|sqrt)", o) else "long" if re.match(r"v_(p?s_)?(rcp|rsq|sqrt|exp|log|sin|cos)", o) else "math"]
    return [{"matrix": "matrix", "salu": "int", "smem": "load", "branch": "branch", "sync": "sync"}.get(k, "math" if o.startswith("v_") else "int")]


def chip(id_):
    path = ROOT / f"chips/{id_}.json"
    doc = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}
    if not doc.get("pipeline"):
        raise Refused(f"chips/{id_}.json doesn't describe the inside of the compute unit.")
    return doc


def slot(chip_, c):
    return "iss_salu" if c == "load" and chip_ not in RDNA else SLOTS[c]                 # CDNA sends scalar loads and scalar maths through one slot


def unit(chip_, c, there):
    return ("mfma" if "mfma" in there else "matrix") if c == "matrix" else UNITS.get(c)


def route(chip_, c, there):
    """The ids of the parts it goes through, in order."""
    regs = "sgpr" if c in ("int", "load") else "vgpr" if c in ("math", "math64", "mul", "long", "matrix", "dual", "memory", "local", "export") else None
    last = ["vmem_data"] if c == "memory" else []
    return [p for p in ("fetch", "ibuf", "arbiter", slot(chip_, c), regs, unit(chip_, c, there), *last, "done") if p in there]


# ---------------------------------------------------------------- two vector instructions in one

def reads_and_writes(row):
    op, _, args = row["text"].partition("\t")
    first, _, rest = args.partition(",")
    out, into = amdtrace.registers(first), amdtrace.registers(rest)
    if re.search(r"v_(fmac|mac|dot2c|dot2acc)", op):
        into |= out                                      # it adds to what is there
    return into, out


def half(row):
    op, _, args = row["text"].partition("\t")
    op = "v_dual_" + amdcore.base(op)[2:]
    return op + " " + (re.sub(r",\s*vcc(_lo)?\s*$", "", args) if "cndmask" in op else args)


def pairs(rows, chip_, wide=32):
    """Every two vector instructions in a row, and whether they could have been one. [{rows, could, kind, why, text}], by asking the assembler."""
    if chip_ not in RDNA or wide != 32:
        return []
    out, last = [], None
    for i, r in enumerate(rows):
        if not r.get("op"):
            last = None                                  # a label: somebody may jump in between
        elif amdcore.base(r["op"]) == "s_delay_alu":
            continue
        elif r["kind"] in ("valu", "trans") and "_dual_" not in r["op"]:
            if last is not None:
                out.append({"rows": [last, i]})
            last = i
        else:
            last = None
    asked = []
    for p in out:
        a, b = (rows[i] for i in p["rows"])
        (ra, wa), (rb, wb) = reads_and_writes(a), reads_and_writes(b)
        if wa & rb:
            p.update(could=False, kind="needs", why=f"The second needs {', '.join(sorted(wa & rb))} from the first.")
        elif wa & wb:
            p.update(could=False, kind="needs", why="Both write the same register.")
        elif any(re.search(r"_(sdwa|dpp|e64_dpp)", r["op"]) for r in (a, b)):
            p.update(could=False, kind="kind", why="A pair can't move data between lanes.")
        else:
            asked += [(p, f"{half(x)} :: {half(y)}") for x, y in ([(a, b)] if wb & ra else [(a, b), (b, a)])]
    said = refused([t for _, t in asked], chip_)
    for (p, text), no in zip(asked, said):
        if no is None:
            p.update(could=True, kind="could", why="They fit in one instruction.", text=text)
        elif not p.get("could") and (p.get("kind") in (None, "kind")):
            kind, why = next(((k, w) for t, k, w in WHY if t in no), ("other", f"The assembler says: {no}."))
            p.update(could=False, kind=kind, why=why)
    return out


def refused(texts, chip_):
    """For each line of assembly None, or what the assembler has against it."""
    if not texts:
        return []
    got = subprocess.run([str(amdcore.core.LLVM / "llvm-mc"), f"-triple={amdcore.TRIPLE}", f"-mcpu={chip_}", "-mattr=+wavefrontsize32", "-filetype=null"], input="\n".join(texts) + "\n", capture_output=True, text=True, timeout=30)
    out = [None] * len(texts)
    for n, why in re.findall(r"^<stdin>:(\d+):\d+: error: (.*)$", got.stderr, re.M):
        out[int(n) - 1] = out[int(n) - 1] or why
    if got.returncode and not any(out):
        raise Refused(f"llvm-mc failed: {got.stderr.strip()[-300:]}")
    return out


def separate(found):
    """The most pairs that share no instruction, first come first served: a run of three makes one pair, not two."""
    out, used = [], set()
    for p in found:
        if p["could"] and not used & set(p["rows"]):
            out.append(p)
            used.update(p["rows"])
    return out


# ---------------------------------------------------------------- the document

def document(got, runs=None, waves=None, function=None):
    """`got` is amdcore.compile_kernel's answer. `runs`: how often each row ran, over `waves` waves; without it every instruction counts once."""
    doc, chip_, rows = chip(got["chip"]), got["chip"], got["rows"]
    parts, names = {p["id"]: p for p in doc["pipeline"]}, {w["id"]: w["name"] for w in doc.get("work", ())}
    wide = next((k.get("wave") or 0 for k in got["kernels"] if not function or k["name"] == function), 0) or (32 if chip_ in RDNA else 64)
    inside = range(len(rows))
    if function:
        f = next((f for f in got["functions"] if f["name"] == function), None)
        inside = range(f["start"], f["end"]) if f else inside
    elif runs:
        inside = range(min(runs), max(runs) + 1)         # the kernel that ran, when no list of functions says where it lies
    out, slots = [], {}
    for i in inside:
        r = rows[i]
        if not r.get("op"):
            continue
        cs, n = classes(r["op"]), (runs or {}).get(i, 0) if runs is not None else 1
        mine = list(dict.fromkeys(slot(chip_, c) for c in cs))
        out.append({"row": i, "line": r["line"], "op": r["op"], "text": r["text"].replace("\t", " "), "classes": cs, "slots": mine, "units": [u for u in dict.fromkeys(unit(chip_, c, parts) for c in cs) if u in parts],
                    "route": list(dict.fromkeys(x for c in cs for x in route(chip_, c, parts))), "runs": n})
        for s in dict.fromkeys(SHARES.get(s, s) for s in mine):
            x = slots.setdefault(s, {"id": s, "name": parts[s]["name"] if s in parts else s, "instructions": 0, "runs": 0, "by": {}})
            x["instructions"] += 1
            x["runs"] += n
            for c in cs:
                if SHARES.get(slot(chip_, c), slot(chip_, c)) == s:
                    x["by"][c] = x["by"].get(c, 0) + n
    each = waves or 1
    for x in slots.values():
        x["a_wave"] = x["runs"] / each
    busy = max((x for x in slots.values() if x["id"] != "iss_internal"), key=lambda x: x["runs"], default=None)
    alone = sum(r["runs"] for r in out if r["slots"] != ["iss_internal"]) / each
    found = [p for p in pairs(rows, chip_, wide) if p["rows"][0] in inside]
    could, made = separate(found), [r["row"] for r in out if "_dual_" in r["op"]]
    return {"chip": chip_, "source": "modelled", "counted": "simulated" if runs is not None else None, "waves": waves, "wave_size": wide, "turn": "4 cycles" if chip_ not in RDNA else "1 cycle", "instructions": out,
            "slots": sorted(slots.values(), key=lambda x: (x["id"] == "iss_internal", -x["runs"])), "busiest": busy["id"] if busy else None, "alone": alone, "together": alone / busy["a_wave"] if busy and busy["runs"] else None,
            "bound": BOUND.get(chip_), "dual": {"made": made, "tried": found, "could": could, "why_not": why_not(chip_, wide)}, "parts": [p for p in doc["pipeline"] if p["kind_of"] != "rule"], "rules": [p for p in doc["pipeline"] if p["kind_of"] == "rule"],
            "names": names, "left_out": left_out(chip_, wide, runs)}


def of_run(tr):
    """The same, counted along a run in the emulator (amdtrace.Trace)."""
    if tr.source != "simulated":
        raise Refused("A recording doesn't say which chip's rules to use. Give the kernel itself.")
    return document({"chip": tr.chip, "rows": tr.rows, "functions": [], "kernels": [{"name": tr.kernel, "wave": tr.wave_size}]}, *counted(tr))


def counted(tr):
    """({row: how often waves ran it}, how many waves)."""
    out = {}
    for steps in tr.steps:
        for i in steps:
            if i >= 0:
                out[i] = out.get(i, 0) + 1
    return out, len(tr.steps)


def why_not(chip_, wide):
    if chip_ in RDNA:
        return None if wide == 32 else "Dual instructions work only in waves of 32 lanes, and this kernel has 64."
    if chip_ == "gfx90a":
        return "This chip has no dual instructions."
    return "AMD says that this chip sometimes sends two vector instructions in one cycle, and doesn't say when. So no pair can be named."


def left_out(chip_, wide, runs):
    out = ["Time. A slot that is needed 100 times a wave can't be done in fewer than 100 turns for each wave; how many more it takes depends on waits, caches and the other waves.",
           "Whether the other waves are ready. Two instructions can go together only from two waves that both have one ready."]
    if chip_ in RDNA:
        out.append("How many of each kind can go in one cycle isn't in AMD's documents for this chip. One a cycle is taken for each slot, and one a cycle from each wave. AMD's paper on the first RDNA chip points that way.")
        if wide == 64:
            out.append("In waves of 64 lanes, vector and memory instructions go out twice, one half after the other. They are counted once here.")
    if chip_ in RDNA and wide == 32:
        out.append("Pairs further apart. Only two vector instructions in a row are tried, and Clang had already moved them where it liked.")
    if runs is None:
        out.append("How often each instruction runs. Every one counts once, also in a loop, until the kernel is run in the emulator.")
    return out


if __name__ == "__main__":
    print(json.dumps(document(amdcore.compile_kernel(Path(sys.argv[1]).read_text(), sys.argv[2])), indent=1))
