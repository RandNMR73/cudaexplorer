"""Can these two instructions start in the same cycle on this core, and if not, why. And which results reach some users sooner or later than others.

Everything comes from embedded/cores/CORE.json, by the rules of core/pairs.py. The answer is about one pair, by what the sources say: it is no time, and nothing was run.
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
for p in (HERE, HERE.parent / "core"):
    if str(p) not in sys.path:
        sys.path.append(str(p))
import emcore as e  # noqa: E402
import pairs  # noqa: E402

COND = "eq|ne|cs|hs|cc|lo|mi|pl|vs|vc|hi|ls|ge|lt|gt|le"
WIDE = r"\bv\d+\.(16b|8h|4s|2d)\b"
A64 = [  # pattern of the name, class: the first that fits
    (r"(adds?|subs?|ands?|orr|eor|bics?|orn|eon|negs?|mvn|adcs?|sbcs?)", "int"), (r"(csel|csinc|csinv|csneg|cset|csetm|cinc)", "int"), (r"(cmp|cmn|tst)", "flags"),
    (r"(lsl|lsr|asr|ror)", "shift"), (r"(ubfx|sbfx|ubfiz|sbfiz|bfi|bfxil|[us]xt[bhw])", "shifted"), (r"mov", "move"), (r"mov[znk]", "shift"), (r"(clz|cls|rbit|rev(16|32)?)", "bits"),
    (r"(mul|madd|msub|mneg|[us]mull|[us]maddl)", "mul"), (r"[us]div", "div"), (rf"(b\.({COND})|b|bl|cbn?z|tbn?z)", "branch"), (r"(br|blr|ret)", "jump"),
    (r"ld(r|ur)(s?[bhw])?|ldp", "load"), (r"st(r|ur)[bh]?|stp", "store"), (r"(ldxr|stxr|ldaxr|stlxr)", "atomic"), (r"(fadd|fsub|fabs|fneg|fmax|fmin)", "fp"), (r"fmul", "fmul"), (r"(fmadd|fmsub|fmla|fmls)", "fmadd"),
    (r"(fdiv|fsqrt)", "fdiv"), (r"aes(e|d|mc|imc)", "crypto")]
THUMB = [
    (r"nop", "nop"), (r"it[te]{0,3}", "it"), (r"(add|sub|rsb|adc|sbc|and|orr|eor|bic|orn)s?w?|mvns?", "int"), (r"(cmp|cmn|tst|teq)", "flags"), (r"(lsl|lsr|asr|ror)s?", "shift"), (r"(movs?|movw|movt)", "move"),
    (r"([us]bfx|bfi|bfc|clz|rbit|rev(16|sh)?|[us]xt[bh])", "bits"), (r"([us]|[us]h|u?q)(add|sub)(8|16)", "simd"), (r"(muls?|mla|mls|[us]mull|[us]mlal)", "mul"), (r"[us]div", "div"),
    (rf"(b({COND})|cbn?z)", "branch"), (r"(b|bl|bx|blx)", "jump"), (r"(ldr(s?[bh])?|ldrd|ldm(ia|db)?|pop|vldr|vldm(ia)?|vpop)", "load"), (r"(str[bh]?|strd|stm(ia|db)?|push|vstr|vstm(ia)?|vpush)", "store"),
    (r"(ldrex|strex)[bh]?", "atomic"), (r"(vadd|vsub|vmul|vabs|vneg)", "fp"), (r"(vfma|vfms|vmla|vmls)", "fma"), (r"(vdiv|vsqrt)", "fdiv")]
MORE = r",\s*(lsl|lsr|asr|ror|[us]xt[bhwx])\b(?!\s*#0\b)"


def _split(text):
    """An instruction's name and its operands, with the brackets kept whole."""
    m = re.match(r"\s*([a-z][\w.]*)\s*(.*?)\s*$", text.lower())
    if not m:
        raise e.Refused("That isn't an instruction. Write one such as `add x0, x1, x2`.")
    return m[1], [x.strip() for x in re.split(r",\s*(?![^\[{]*[\]}])", m[2]) if x.strip()]


def _regs(text, arch):
    """The registers named in a piece of text, as the model names them: x3 or r3, v3 for floats and vectors, whatever width it is used at."""
    out = []
    for m in re.finditer(r"\b(sp|lr|pc|[xwrvsdqhb]\d+)(?:-[rsd]?(\d+))?\b", text):
        a, n = m[1], re.sub(r"\D", "", m[1])
        if a in ("sp", "lr", "pc"):
            out.append(a)
            continue
        for i in range(int(n), int(m[2] or n) + 1):
            if arch == "arm64":
                out.append(("x" if a[0] in "xw" else "v") + str(i))
            else:                                                       # d3 is s6 and s7 there
                out += [f"r{i}"] if a[0] == "r" else [f"v{2 * i}", f"v{2 * i + 1}"] if a[0] == "d" else [f"v{i}"]
    return out


def read(text, arch, classes):
    """One instruction as core/model.py takes it: its class, what it reads and what it writes. Refuses what these tables don't know."""
    name, args = _split(text)
    plain = name if arch == "arm64" else re.sub(r"\.(w|n)$", "", name)
    bare = plain if arch == "arm64" else plain.split(".")[0]
    cls = next((c for pattern, c in (A64 if arch == "arm64" else THUMB) if re.fullmatch(pattern, bare)), None)
    whole = ", ".join(args)
    if arch == "arm64":
        if re.search(WIDE, whole) and cls in ("int", "fp", "fmul", "mul"):
            cls = "vmul" if cls in ("fmul", "mul") else "simd"
        elif re.search(r"\bv\d+\.2s", whole) and cls in ("fp", "fmul"):
            pass                                                        # a 64-bit vector takes one of the two halves, as a scalar does
        elif re.search(r"\bv\d+\.", whole) and cls not in ("crypto", "fmadd"):
            cls = None
        elif cls in ("int", "flags") and re.search(MORE, whole):
            cls = "shifted"
        elif cls == "move" and args[-1:] and args[-1].startswith("#"):
            cls = "shift"                                               # GCC's table has it there
    else:
        if cls in ("int", "flags") and re.search(MORE, whole):
            cls = "intshift"
        if cls in ("fp", "fma", "fdiv") and ".f64" in plain:
            cls = {"fp": "fp64", "fma": "fma64", "fdiv": "fdiv64"}[cls]
        own = "carry" if cls == "int" and re.fullmatch(r"(adc|sbc)s?", bare) else {"vadd.f64": "fadd64", "vsub.f64": "fadd64", "vsqrt": "fsqrt", "vsqrt.f64": "fsqrt64", "vmla": "fmla", "vmls": "fmla", "vmla.f64": "fmla64", "vmls.f64": "fmla64"}.get(bare + (".f64" if ".f64" in plain else ""))
        if own in classes:                                              # a core's file may tell these apart
            cls = own
        elif cls == "fp64" and "fadd64" in classes and bare != "vmul":
            cls = "fsign64"                                             # its fp64 is the multiply, and nothing is said of vabs and vneg
    if cls not in classes:
        raise e.Refused(f"{name} isn't one of the instructions there are facts for on this core. Its kinds: {', '.join(classes)}.")
    op = {"class": cls, "text": " ".join(text.split()), "uses": [], "defs": []}
    if cls in ("nop", "it"):
        return dict(op, removed=True) if cls == "nop" else op
    if cls in ("branch", "jump"):
        op["uses"] = _regs(args[0], arch) if args and bare in ("cbz", "cbnz", "tbz", "tbnz", "br", "blr", "bx", "blx") else ["flags"] if re.fullmatch(rf"b\.?({COND})", bare) else []
        return op
    if not args:
        raise e.Refused(f"{name} needs its operands, as in `{classes[cls]}`.")
    where = [i for i, a in enumerate(args) if a.startswith("[")]
    if cls in ("load", "store", "atomic") and where:
        base = _regs(args[where[0]], arch)
        data = [r for a in args[:where[0]] for r in _regs(a, arch)]
        moved = base[:1] if args[where[0]].endswith("!") or len(args) > where[0] + 1 else []
        op.update(uses=[*(data if cls == "store" else []), *base], defs=[*(data if cls != "store" else []), *moved])
        if moved:
            op["quick"] = moved
        if cls == "store" and data:
            op["data"] = data[0]
        return op
    if cls in ("load", "store"):                                        # ldm, push and their like
        listed = _regs(args[-1], arch)
        base = _regs(args[0], arch)[:1] if len(args) > 1 else ["sp"]
        op.update(uses=[*(listed if cls == "store" else []), *base], defs=[*(listed if cls == "load" else []), *(base if len(args) == 1 or args[0].endswith("!") else [])])
        return op
    every = [_regs(a, arch) for a in args]
    if bare in ("cmp", "cmn", "tst", "teq"):
        return dict(op, uses=[r for x in every for r in x], defs=["flags"])
    two = 2 if arch != "arm64" and bare in ("umull", "smull", "umlal", "smlal") else 1
    op["defs"], rest = [r for x in every[:two] for r in x], [r for x in every[two:] for r in x]
    fused = cls in ("fma", "fma64", "fmla", "fmla64") or bare in ("fmla", "fmls")
    again = fused or bare in ("movk", "movt", "bfi", "bfxil", "umlal", "smlal", "aese", "aesd") or arch != "arm64" and len(args) == 2 and cls in ("int", "carry", "shift", "mul") and not bare.startswith("mvn")
    op["uses"] = rest + (op["defs"][:] if again else [])
    if bare in ("adc", "adcs", "sbc", "sbcs", "csel", "csinc", "csinv", "csneg", "cset", "csetm", "cinc"):
        op["uses"].append("flags")
    if fused:
        sums, early = op["defs"][:], rest
    elif bare in ("umlal", "smlal"):
        sums, early = op["defs"][:], rest
    elif bare in ("madd", "msub", "umaddl", "smaddl", "fmadd", "fmsub", "mla", "mls") and len(every) > 3:
        sums, early = every[3], every[1] + every[2]
    elif cls == "intshift" and len(every) > 2 and every[1] and every[2]:
        sums, early = every[1], [r for x in every[2:] for r in x]       # the input that isn't shifted
    else:
        sums = early = []
    if [r for r in sums if r not in early]:                             # a register that is multiplied as well is wanted early
        op["late_ones"] = [r for r in sums if r not in early]
    if cls in ("int", "carry", "intshift", "shifted", "shift", "move", "mul") and re.fullmatch(r"(add|sub|and|bic|neg|adc|sbc|rsb|orr|eor|orn|mvn|lsl|lsr|asr|ror|mov|mul)s", bare):
        op["defs"].append("flags")
    return op


# ---------------------------------------------------------------- what the core's file says

def core_of(b):
    x = e.inside(b)
    c = x["cores"][0]
    return x, c, {w["id"]: w for w in x["work"] if w.get("core") == c["id"]}


def arrives(work, a, b_, reg):
    """When `reg`, made by instruction a, can be used by b: (cycles after a's start, the value that says so), or (None, what says that it isn't known). As core/model.py does it."""
    made = work.get(a["class"], {})
    kind = "data" if b_["class"] not in ("load", "store") or reg == b_.get("data") else "address"
    v = next((f["latency"] for f in made.get("feeds", []) if (b_["class"] in f["to"] or f["to"] == ["all"]) and f.get("as") in (None, kind)), made.get("latency"))
    if not v or v.get("value") is None or reg in a.get("quick", ()):
        return None, v if reg not in a.get("quick", ()) else None
    late = work.get(b_["class"], {}).get("late") if reg in b_.get("late_ones", ()) else None
    return max(0, v["value"] - (late["value"] if late else 0)), v


def _unit(x, core, a, b_):
    """The one unit that both need, when it is known to be the only one, or None."""
    slots = []
    for p in x["pipeline"]:
        if p.get("core") == core and p["kind_of"] == "unit":
            n = (p.get("count") or {}).get("value")
            slots += [(p, i) for i in range(int(n or 2))]               # not known: nothing is claimed from it
    for_a, for_b = ([s for s in slots if op["class"] in s[0].get("takes", ())] for op in (a, b_))
    if not for_a or not for_b or any((s[0]["id"], s[1]) != (t[0]["id"], t[1]) for s in for_a for t in for_b):
        return None
    return for_a[0][0]


def _narrow(x, core):
    """The narrowest place on the way to the units: how many instructions start in a cycle."""
    got = [p for p in x["pipeline"] if p.get("core") == core and p["kind_of"] == "width" and p["stage"] != "end" and p["width"]["unit"] == "instructions" and p["width"]["value"]]
    return min(got, key=lambda p: p["width"]["value"])["width"]


def ask(b, first, second, known=None):
    """{"can": "together" | "apart" | "open", "says", "reasons": [{"text", "says", "source", "kind", "by", "weak", "note", "decides"}]} for two instructions in program order.
    Each is an instruction, or the name of a kind of work, which stands for its example with registers of its own."""
    x, c, work = known or core_of(b)
    if c.get("order") != "in":
        raise e.Refused(f"The {c['name']} starts whatever is ready, in any order, so there are no rules about pairs. Its widths and units, drawn above, say what fits in a cycle.")
    classes, ops = {k: w.get("example", "") for k, w in work.items()}, []
    for t in (first, second):
        if not isinstance(t, str) or not t.strip() or len(t) > 200:
            raise e.Refused("Give two instructions, such as `ldr x0, [x1]` and `add x2, x0, x3`, or two kinds of work.")
        kind = next((k for k, w in work.items() if t.strip().lower() in (k, w["name"].lower())), None)
        kind = None if kind == "nop" else kind
        ops.append(dict({"class": kind, "text": classes[kind], "uses": [], "defs": []}, free=True) if kind else {"class": None, "text": t.strip(), "uses": [], "defs": []} if b["build"]["arch"] == "riscv32" else read(t, b["build"]["arch"], classes))
    one, two = ops
    reasons, width = [], _narrow(x, c["id"])

    def reason(text, v, says):
        reasons.append(dict({"text": text, "says": says}, **{k: v[k] for k in ("source", "kind", "by", "weak", "note") if v and v.get(k)}))

    if width["value"] < 2:
        reason("This core starts one instruction a cycle, so no two ever start together.", width, "apart")
    for r in dict.fromkeys(two["uses"]) if not one.get("free") and not two.get("free") else ():
        if r in one["defs"]:
            n, v = arrives(work, one, two, r)
            what = "the flags" if r == "flags" else "the moved pointer, " + r + "," if r in one.get("quick", ()) else r
            if n is None:
                reason(f"The second needs {what} from the first, and no source read says when that is ready.", v if v and v.get("kind") != "unknown" else None, "open")
            elif n > 0:
                reason(f"The second needs {what} from the first: ready {n:g} cycle{'' if n == 1 else 's'} after the first starts.", v, "apart")
            else:
                reason(f"The second needs {what} from the first: ready in the same cycle.", v, "together")
    unit = None if None in (one["class"], two["class"]) or one.get("removed") or two.get("removed") else _unit(x, c["id"], one, two)
    if unit:
        reason(f"Both need the {unit['name'][0].lower() + unit['name'][1:]}, and there is one.", unit["count"], "apart")
    if width["value"] > 1:
        says, case = pairs.says(pairs.rules(x, c["id"]), one, two)
        if case:
            reason(f"The rule for {case['text']}" + (f" holds only {case['only']}" if case.get("only") else "") + ".", case, {"kept": "apart", "joined": "together"}.get(says, "open"))
        elif not any(y["says"] == "apart" for y in reasons):
            reason("No source read says whether these two kinds start together.", None, "open")
    can = "apart" if any(r["says"] == "apart" and not r.get("weak") for r in reasons) else "open" if any(r["says"] == "open" or r.get("weak") for r in reasons) else "together"
    for r in reasons:
        r["decides"] = r["says"] == can or can == "open" and bool(r.get("weak"))
    return {"can": can, "first": one["text"], "second": two["text"], "classes": [one["class"], two["class"]], "reasons": sorted(reasons, key=lambda r: not r["decides"]),
            "says": {"apart": "They can't start together", "together": "They can start together", "open": "Not known for sure"}[can]}


def matrix(b):
    """Every kind of work after every other, each with registers of its own: {"kinds": [{"id", "name", "example"}], "cells": [["together" | "apart" | "open"]]}, or None where no two start together."""
    known = x, c, work = core_of(b)
    if c.get("order") != "in" or _narrow(x, c["id"])["value"] < 2:
        return None
    kinds = [k for k in work if work[k].get("example") and k != "nop"]
    return {"kinds": [{"id": k, "name": work[k]["name"], "example": work[k]["example"]} for k in kinds], "cells": [[ask(b, one, two, known)["can"] for two in kinds] for one in kinds]}


def shortcuts(b):
    """Results that come sooner or later than their kind's latency: [{"from", "to": [names], "as", "latency", "usual"}], and sums that may come late: [{"to", "late"}]."""
    _, _, work = core_of(b)
    name = lambda k: work[k]["name"] if k in work else "Everything"    # noqa: E731
    return {"feeds": [{"from": w["name"], "to": [name(k) for k in f["to"]], "as": f.get("as"), "latency": f["latency"], "later": f.get("later"), "usual": (w.get("latency") or {}).get("value")} for w in work.values() for f in w.get("feeds", [])],
            "late": [{"to": w["name"], "late": w["late"]} for w in work.values() if w.get("late")]}
