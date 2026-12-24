"""RISC-V for the instruction atlas: builds data/riscv64.json.gz from the LLVM installed here, and answers from it.

    python3 cpu/isa/riscv.py            build it again, about a minute

walk.cpp finds every form and its bits, by asking LLVM's encoder and decoder. This file names the fields as the RISC-V manual does, takes the times from
llvm-mca, and compiles small pieces of C to say what becomes what and what is nearest on ARM. Vector times hang on how registers are grouped, so each is asked for twice:
one register (LMUL 1) and eight (LMUL 8), both with 32-bit elements where the instruction has them.
"""
from __future__ import annotations

import gzip
import json
import re
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
BIN = Path("/opt/homebrew/opt/llvm/bin")
DATA = HERE / "data" / "riscv64.json.gz"
X = "zero ra sp gp tp t0 t1 t2 s0 s1 a0 a1 a2 a3 a4 a5 a6 a7 s2 s3 s4 s5 s6 s7 s8 s9 s10 s11 t3 t4 t5 t6".split()
F = [*(f"ft{i}" for i in range(8)), "fs0", "fs1", *(f"fa{i}" for i in range(8)), *(f"fs{i}" for i in range(2, 12)), "ft8", "ft9", "ft10", "ft11"]
KIND = r"\.(vvm|vxm|vim|vfm|vv|vx|vi|vf|wv|wx|wi|wf|vs|mm|vm)$"
ORDERS = {"aq": ("acquire", "Later memory accesses stay after it."), "rl": ("release", "Earlier memory accesses stay before it."), "aqrl": ("acquire and release", "No memory access moves across it.")}
ROUND = {"0": "to nearest, ties to even", "1": "toward zero", "2": "down", "3": "up", "4": "to nearest, ties away from zero", "7": "as the frm register says"}
SEW, LMUL = {"0": "8-bit elements", "1": "16-bit elements", "2": "32-bit elements", "3": "64-bit elements"}, {"0": "1 register", "1": "2 registers", "2": "4 registers", "3": "8 registers", "5": "1/8 of a register", "6": "1/4 of a register", "7": "1/2 of a register"}
VTYPE = [{"name": "vlmul", "low": 20, "width": 3, "values": LMUL, "say": "how many registers count as one"}, {"name": "vsew", "low": 23, "width": 3, "values": SEW, "say": "the size of an element"},
         {"name": "vta", "low": 26, "width": 1, "values": {"0": "elements past the end keep their value", "1": "elements past the end may be overwritten"}}, {"name": "vma", "low": 27, "width": 1, "values": {"0": "elements the mask leaves out keep their value", "1": "elements the mask leaves out may be overwritten"}}]


# ---------------------------------------------------------------- names

def page_of(name):
    """The page a mnemonic is on: vadd.vv, .vx and .vi share one, and so do the orderings of an atomic."""
    if re.match(r"(amo|lr\.|sc\.)", name):
        return re.sub(r"\.(aq|rl|aqrl)$", "", name)
    if m := re.match(r"(c\.mop|mop\.rr?)\.\d+$", name):
        return m[1]
    if name[0] != "v" or re.match(r"v[sz]ext", name):
        return name
    return re.sub(r"^(vf?mv\.v)\.[vxif]$", r"\1", re.sub(KIND, "", name))


def register(reg):
    """LLVM's name of a register as an assembler has it."""
    m = re.match(r"([XFV])(\d+)", reg)
    return {"X": X, "F": F}[m[1]][int(m[2])] if m and m[1] != "V" else f"v{m[2]}" if m else reg.lower()


def means(field, value):
    """What a register field's value stands for. A field of three bits holds registers 8 to 15."""
    if not re.fullmatch(r"[rfv](d|s[123])", field["name"]) or "fixed" in field:
        return ""
    n = value + (8 if len(field.get("bits", [])) == 3 or field.get("width") == 3 else 0)
    return f"v{n}" if field["name"][0] == "v" else F[n] if field["name"][0] == "f" else X[n]


# ---------------------------------------------------------------- building

def run(cmd, text=None):
    r = subprocess.run([str(x) for x in cmd], input=text, capture_output=True, text=True)
    if r.returncode:
        raise SystemExit(f"{Path(cmd[0]).name} failed:\n{r.stderr[:2000]}")
    return r.stdout


def singles(forms, attr):
    """{(op, operand): {bit: value}}: what each immediate reads as with only one of its bits set. It shows the order of scattered bits, their step and the sign."""
    jobs = []
    for f in forms:
        for n, o in enumerate(f["ops"]):
            if not o.get("class") and len(o.get("bits", [])) > 1:
                size, w = len(f["hex"]) // 2, f["word"]
                for b in o["bits"]:
                    w &= ~(1 << b)
                jobs += [(f["op"], n, b, (w | 1 << b).to_bytes(size, "little").hex()) for b in o["bits"]]
    text = "\n".join(" ".join("0x" + code[i:i + 2] for i in range(0, len(code), 2)) for *_, code in jobs)
    said = subprocess.run([str(BIN / "llvm-mc"), "-triple=riscv64", f"-mattr={attr}", "--disassemble", "-show-inst", "-show-encoding"], input=text, capture_output=True, text=True).stdout
    got = {}
    for one in re.split(r"(?=\n\t\S)", said):
        m, code = re.search(r"<MCInst #\d+ (\w+)((?:.|\n)*)", one), re.search(r"encoding: \[([^\]]*)\]", one)
        if m and code:
            got[code[1].replace("0x", "").replace(",", "")] = m[1], [x and int(x) for x in re.findall(r"<MCOperand (?:Reg:\S+|Imm:(-?\d+)|Expr.*?)>", m[2])]
    out = {}
    for op, n, b, code in jobs:
        name, ops = got.get(code, ("", []))
        if name == op and n < len(ops) and ops[n] != "":
            out.setdefault((op, n), {})[b] = ops[n]
    return out


def place(bits):
    """{low, width} or {bits} for bit numbers, highest first."""
    return {"low": bits[-1], "width": len(bits)} if bits == list(range(bits[0], bits[-1] - 1, -1)) else {"bits": bits}


def fields(f, order):
    size, word, out, used = len(f["hex"]) * 4, f["word"], [], set()
    for n, o in enumerate(f["ops"]):
        bits = sorted(o.get("bits", []), reverse=True)
        if not bits or "tied" in o or used & set(bits):
            continue
        if o.get("class") and o["class"] != "VMV0" and size == 32:        # a register that must be a multiple of 2, 4 or 8 has low bits that never move
            low = next(a for a in (7, 15, 20, 27) if a <= bits[-1] < a + 5)
            bits = list(range(low + 4, low - 1, -1))
        elif o.get("class") and size == 16 and bits[-1] in (3, 8):
            bits.append(bits[-1] - 1)
        used |= set(bits)
        x = place(bits)
        if o.get("class") == "VMV0":
            out.append({"name": "vm", **x, "values": {"0": "only the elements v0 picks", "1": "every element"}})
        elif o.get("class"):
            kind = "v" if o["class"].startswith("VR") else "f" if o["class"].startswith("FPR") else "r"
            where = bits[-1]
            say = ("d", "where the result goes") if o.get("def") else ({7: "s1", 15: "s1", 20: "s2", 2: "s2", 27: "s3"}[where], "")
            if where == 7 and size == 32 and not o.get("def"):
                say = ("s3", "what is stored")
            out.append({"name": kind + say[0], **x, **({"say": say[1]} if say[1] else {})})
        elif f["op"] in ("VSETVLI", "VSETIVLI") and bits[-1] == 20:
            out += VTYPE
            used -= set(bits) - {b for v in VTYPE for b in range(v["low"], v["low"] + v["width"])}
        elif bits == [14, 13, 12] and f["plain"].startswith(("f", "vf")):
            out.append({"name": "rm", **x, "values": ROUND, "say": "how to round"})
        elif f["op"] == "FENCE":
            out.append({"name": "pred" if bits[-1] == 24 else "succ", **x, "say": "earlier accesses: 8 device input, 4 device output, 2 reads, 1 writes" if bits[-1] == 24 else "later accesses, in the same way"})
        else:
            got = order.get((f["op"], n), {})
            name = "csr" if f["op"].startswith("CSR") and bits[-1] == 20 else "imm"
            if len(bits) > 1:
                if set(got) == set(bits):
                    bits = sorted(bits, key=lambda b: -abs(got[b]))
                    if len({abs(v) for v in got.values()}) < len(bits):
                        raise SystemExit(f"{f['op']}: two bits of its immediate read the same: {got}")
                elif "low" not in x and not re.match(r"C_|VROR", f["op"]):
                    raise SystemExit(f"{f['op']}: the order of its immediate's bits isn't known: {got}")
                x = place(bits)
            step = min((abs(v) for v in got.values()), default=1)
            sign = got and min(got.values()) < 0
            out.append({"name": name, **x, **({"signed": True} if sign else {}), **({"say": f"in steps of {step}"} if step > 1 and step & step - 1 == 0 and set(got) == set(o["bits"]) else {})})
    # what is left never changes
    free = f["free"]
    fixed = [b for b in range(size) if b not in used and not free >> b & 1]
    whole = lambda a, b: all(x in fixed for x in range(a, b + 1))  # noqa: E731
    v = "v" if word & 0x7f == 0x57 else "r"
    known = [("op", 0, 1), ("funct3", 13, 15)] if size == 16 else [("opcode", 0, 6), ("funct3", 12, 14), *([("funct5", 27, 31), ("aq", 26, 26), ("rl", 25, 25)] if word & 0x7f == 0x2f else []), ("rd", 7, 11), (v + "s1", 15, 19), (v + "s2", 20, 24), ("funct7", 25, 31), ("funct6", 26, 31)]
    names = {x["name"] for x in out}

    def keep(name, a, b):
        base, n = name, 2
        while name in names:
            name, n = f"{base}_{n}", n + 1
        names.add(name)
        out.append({"name": name, "low": a, "width": b - a + 1, "fixed": word >> a & (1 << b - a + 1) - 1})
        for x in range(a, b + 1):
            fixed.remove(x)
    for name, a, b in known:
        if whole(a, b):
            keep(name, a, b)
    while fixed:
        a = b = fixed[0]
        while b + 1 in fixed:
            b += 1
        keep(f"funct{b - a + 1}", a, b)
    return sorted(out, key=lambda x: -(x["low"] + x["width"] if "low" in x else max(x["bits"])))


def vector(f):
    return "VL" in f["reads"]


def timed(forms, cpu):
    """{op: [[latency, every, uops] at LMUL 1, the same at LMUL 8]} from llvm-mca, which takes the grouping from the vsetvli before a line."""
    out = {}
    mine = [f for f in forms if f["timing"].get(cpu) and f["exact"]]
    wide = lambda f: re.match(r"vf?[wn](?!eg|ot|ms|ma|xor|mand|nor)", f["plain"]) or re.search(r"seg|\.vf\d", f["plain"])  # noqa: E731 - already works on several registers at once
    rounds = [(0, "e32,m1", mine), (0, "e64,m1", mine), (0, "e16,m1", mine), (1, "e32,m8", [f for f in mine if vector(f) and not wide(f)])]
    for at, how, todo in rounds:
        todo = [f for f in todo if len(out.get(f["op"], [])) == at]
        if not todo:
            continue
        lines = []
        for f in todo:
            # one region each, since a listing leaves out what it can't time
            lines.append(f"# LLVM-MCA-BEGIN {f['op']}\nvsetvli zero,a0,{how},ta,ma\n{f['plain'] if not f['plain'].startswith('c.') else f['plain']}\n# LLVM-MCA-END\n" if vector(f) else f"# LLVM-MCA-BEGIN {f['op']}\n{f['plain']}\n# LLVM-MCA-END\n")
        r = subprocess.run([str(BIN / "llvm-mca"), "-mtriple=riscv64", f"-mcpu={cpu}", "-instruction-tables", "-instruction-info", "-iterations=1", "-skip-unsupported-instructions=any", "--json"], input="".join(lines), capture_output=True, text=True)
        try:
            regions = json.loads(r.stdout)["CodeRegions"]
        except ValueError:
            raise SystemExit(f"llvm-mca for {cpu}: {r.stderr[:800]}") from None
        for g in regions:
            info = g.get("InstructionInfoView", {}).get("InstructionList", [])
            op = g["Name"]
            f = next(x for x in todo if x["op"] == op)
            if len(info) == 1 + vector(f):
                x = info[-1]
                out.setdefault(op, []).append([x["Latency"], round(x["RThroughput"], 4), x["NumMicroOpcodes"]])
    return out


def c_code(pages):
    """What small pieces of C become here and on ARM: ({page: [entry]}, {page: [near]})."""
    import learn
    said = learn.snippets()
    top = "#include <stdint.h>\n#include <stddef.h>\n"
    text = top + "\n".join(re.sub(r"\bF\(", f"s{i}(", code, count=1) for i, (_, code) in enumerate(said)) + "\n"
    asm = run([BIN / "clang", "--target=riscv64-linux-gnu", "-march=rva23u64", "-mrvv-vector-bits=zvl", "-O3", "-w", "-ffp-contract=fast", "-fno-math-errno", "-fno-asynchronous-unwind-tables", "-ffreestanding", "-S", "-x", "c", "-", "-o", "-"], text)
    rows, now = {}, None
    for x in asm.splitlines():
        if m := re.match(r"s(\d+):", x):
            now = rows.setdefault(int(m[1]), [])
        elif now is not None and re.match(r"\t[a-z]", x):
            now.append(re.sub(r"\s*#.*", "", x.strip()).replace("\t", " "))
    arm = json.loads(gzip.decompress((HERE / "data/arm64.json.gz").read_bytes()))
    page = {f["op"]: f["m"] for f in arm["forms"]}
    there = learn.plain()["arm64"]
    code, near = {}, {}
    core = lambda t: not re.match(r"(vset|ret|v?mv1r|[bh]?l[bhwd]u?\b|s[bhwd]\b|f[ls][hwd]\b|v[ls]e\d|v[ls]\dr|ld[prub]|st[prub]|ld1|st1)", t)  # noqa: E731
    for i, (say, _) in enumerate(said):
        mine = [t for t in rows.get(i, []) if not t.startswith("ret")]
        main = [t for t in mine if core(t)]
        for t in dict.fromkeys(main) if len(main) <= 3 else []:
            p = page_named(t.split()[0], pages)
            if p and len(code.setdefault(p, [])) < 8:
                code[p].append({"say": say, **({"lines": mine} if len(mine) > 1 else {})})
        other = [(op, t) for op, t in there[i][1] if core(t)]
        if len(main) == 1 and len(other) == 1 and other[0][0] in page and (p := page_named(main[0].split()[0], pages)):
            got = near.setdefault(p, [])
            if len(got) < 4 and all(n["id"] != page[other[0][0]] for n in got):
                got.append({"set": "arm64", "id": page[other[0][0]], "close": "near", "say": f"The same C becomes it: {say}", "text": other[0][1]})
    return code, near


def page_named(name, pages):
    p = page_of(name)
    return p if p in pages else next((k for k, x in pages.items() if any(a["id"] == name for a in x.get("also", []))), None)


def build():
    import build as shared
    import rvsay
    sys.path.insert(0, str(HERE.parent))
    import catalog
    chips = [c for c in catalog.CHIPS.values() if c["arch"] == "riscv64"]
    with tempfile.TemporaryDirectory(prefix="isa-riscv-") as tmp:
        exe = shared.compile_walk(tmp)
        forms = [json.loads(x) for x in run([exe, "riscv64", "forms", "0/1", *(c["cpu"] for c in chips)]).splitlines()]
        about = {x["feature"]: x["about"] for x in map(json.loads, run([exe, "riscv64", "cpus"]).splitlines()) if "feature" in x}
    clash = {"e", "zfinx", "zdinx", "zhinx", "zhinxmin", "zcmp", "zcmt", "zce", "zcf", "zclsd", "zilsd"}                   # as walk.cpp has it
    attr = ",".join("+" + k for k, v in about.items() if v.startswith("'") and not k.startswith(("x", "experimental", "zvl")) and k not in clash)
    order, times = singles(forms, attr), {c["cpu"]: timed(forms, c["cpu"]) for c in chips if catalog.table("riscv64", c["cpu"])["table"]}
    pages = {}
    for f in sorted(forms, key=lambda f: (f["plain"].startswith("c."), len(f["op"]), f["op"])):
        name = f["plain"].split()[0]
        p = page_of(name)
        if p not in pages:
            say, kind = rvsay.about(p)
            pages[p] = {"id": p, "say": say, "kind": kind, "forms": [], "also": []}
        x, page = {"id": f["op"], "text": f["plain"], "code": f["hex"]}, pages[p]
        x["parts"] = [{"name": "word" if len(f["hex"]) == 8 else "half word", "code": f["hex"], "order": "little", "fields": fields(f, order)}]
        enough = f.get("enough", [])
        if enough:
            x["needs"] = [{"any": [*enough, "v"]}] if any(k.startswith("zve") for k in enough) else enough if len(enough) == 1 else [{"any": enough}]
        gone = [c["id"] for c in chips if c["cpu"] not in f["timing"]]
        if gone:
            x["absent"] = gone
        x["acts"] = [a for a in ("load", "store", "branch") if a in f["is"]] or (["branch"] if re.match(r"(c\.)?j(al)?r?\b", name) else [])
        x["state"] = state(f, name)
        x["t"] = {c["id"]: [times[c["cpu"]].get(f["op"], []), [] if vector(f) else [f"{a} × {n}" for a, n in (f["timing"][c["cpu"]] or [0] * 6)[4] or []]] for c in chips if c["cpu"] in times and c["id"] not in gone}
        if m := re.search(r"\.(aq|rl|aqrl)$", name):
            x["notes"] = [{"id": "order", "verdict": ORDERS[m[1]][0], "level": "good", "say": ORDERS[m[1]][1]}]
        page["forms"].append({k: v for k, v in x.items() if v or k in ("text", "code", "t")})
        also = {} if name == p else {name: ["", f["hex"]]}
        if not name.startswith("c."):
            also |= f.get("also", {})
        page["also"] += [{"id": a, "code": v[1], **({"say": rvsay.PLAIN[a][0]} if a in rvsay.PLAIN else {})} for a, v in also.items() if a != p and all(a != y["id"] for y in page["also"])]
    code, near = c_code(pages)
    for p, x in pages.items():
        x.update({k: v[p] for k, v in (("code", code), ("near", near)) if p in v})
        if p.startswith("c.") and p[2:] in pages:
            x.setdefault("near", []).append({"set": "riscv64", "id": p[2:], "close": "same", "say": "The four-byte form, with any register and a larger constant"})
        if not x["also"]:
            del x["also"]
    data = {"llvm": run([BIN / "llvm-mc", "--version"]).split("version ")[1].split()[0], "attr": attr, "chips": [{"id": c["id"], "title": c["name"], "cpu": c["cpu"], **{k: v for k, v in catalog.table("riscv64", c["cpu"]).items() if k in ("table", "own")}} for c in chips], "pages": list(pages.values())}
    shared.write(DATA, data)
    print(f"riscv64: {len(forms)} forms on {len(pages)} pages, {sum(not x['say'] for x in pages.values())} without a sentence; {DATA.stat().st_size // 1024} KB")
    for c in chips:
        have = [f for x in pages.values() for f in x["forms"] if c["id"] not in f.get("absent", [])]
        print(f"  {c['name']}: has {len(have)}, times for {sum(bool(f['t'].get(c['id'], [[]])[0]) for f in have)}")


def state(f, name):
    out = []
    for o in f["ops"]:
        if o.get("class") and o.get("is") and "tied" not in o:
            both = any(p.get("tied") is not None and p.get("is") == o["is"] for p in f["ops"])
            out.append({"name": register(o["is"]), "how": "both" if both else "write" if o.get("def") else "read", **({"role": "address"} if o["type"] == 3 else {})})
    out += [{"name": "memory", "how": "both" if {"load", "store"} <= set(f["is"]) else "read" if "load" in f["is"] else "write"}] if {"load", "store"} & set(f["is"]) else []
    how = {}
    for k, w in (("reads", "read"), ("writes", "write")):
        for r in f[k]:
            how[r.lower()] = "both" if r.lower() in how else w
    # what LLVM doesn't say, by the manual's rules
    if re.match(r"(vsaddu?|vssubu?|vsmul|vnclipu?)\.", name):
        how["vxsat"] = "write"
    if re.match(r"(vaaddu?|vasubu?|vssr[la]|vsmul|vnclipu?)\.", name):
        how["vxrm"] = "read"
    if re.search(r"^vl.*ff\.v$", name):
        how["vl"] = "both"
    if re.match(r"v?f(w|n)?(add|sub|rsub|mul|div|rdiv|sqrt|rsqrt7|rec7|min|max|n?madd|n?msub|n?macc|n?msac|cvt|cvtmod|round|roundnx|eq|lt|le|leq|ltq|minm|maxm|redosum|redusum|redmax|redmin)(bf16)?\.|vmf(eq|ne|lt|le|gt|ge)\.", name):
        how["fflags"] = "write"
    return out + [{"name": register(r.upper()) if re.fullmatch(r"x\d+", r) else r, "how": w, "implicit": True} for r, w in how.items()]


# ---------------------------------------------------------------- answering

STATES = {"memory": "", "vl": "How many elements vector instructions work on", "vtype": "The element size and register grouping, set by vsetvli", "vxrm": "How fixed-point vector instructions round", "vxsat": "Set when a vector result was held to its range",
          "fflags": "Which floating-point exceptions have happened", "frm": "How floating-point instructions round", "ssp": "The shadow stack pointer", "ra": "The return address"}


def document(d):
    """The set as isa/FORMAT.md has it."""
    ids = [c["id"] for c in d["chips"]]
    rows = []
    for p in d["pages"]:
        fs = []
        for f in p["forms"]:
            f = dict(f)
            f["times"] = [t for c, (got, ports) in f.pop("t").items() for t in times(c, got, ports, any(s["name"] == "vl" for s in f.get("state", [])))]
            fs.append(f)
        rows.append({**p, "forms": fs})
    return {
        "format": 1, "id": "riscv64", "title": "RISC-V", "aliases": ["risc-v", "rv64", "rvv", "rv64gcv"], "about": f"Every standard 64-bit RISC-V instruction LLVM {d['llvm']} knows, vectors included.",
        "chips": [{"id": c["id"], "title": c["title"], "detail": f"LLVM's table: {c['table']}" if c["table"] else "LLVM has no timing table for it"} for c in d["chips"]], "encoding": {"bits": None, "order": "little"},
        "sources": {"llvm": {"title": "LLVM's scheduling tables", "version": d["llvm"], "url": "https://llvm.org", "licence": "Apache-2.0 WITH LLVM-exception", "detail": "Asked through llvm-mca. Nothing ran."}},
        "states": [{"id": k, **({"about": v} if v else {})} for k, v in STATES.items()], "times": {"ports": {"title": "Runs on", "about": "The groups of execution units LLVM's table charges, and for how many cycles."}},
        "notes": {"order": {"title": "Order", "about": "What other memory accesses may not move across it"}}, "home": "/cpu/",
        "try": [["vfmacc.vv v8, v9, v10", "a line"], ["57 04 95 02", "bytes"], ["needs zbb", "an extension"], ["reads vxrm", "a property"]],
        "caveats": ["No time here was measured: this Mac can't run RISC-V, and an emulator has no cycles.", "A vector instruction's time hangs on how many registers it works on at once. The first number is for one register (LMUL 1), and LMUL 8 has its own row.",
                    "Left out: instructions only one maker has, drafts, and Zfinx, Zcmp, Zcmt and Zilsd, which give the same bits a second meaning."],
        "instructions": rows, }


def times(chip, got, ports, vec):
    base = {"source": "modelled", "by": "llvm", "chips": [chip]}
    out = []
    for i, row in enumerate(got):
        extra = {"when": "LMUL 8, eight registers at once"} if i else {"why": "For one register (LMUL 1)"} if vec else {}
        out += [{"what": k, "value": v, **extra, **base} for k, v in zip(("latency", "every", "uops"), row)]
    if not got:
        out.append({"what": "latency", "value": None, "why": "LLVM's table has no entry for it", **base})
    return out + ([{"what": "ports", "text": ", ".join(ports), **base}] if ports else [])


def make(Set, Refused, mc):  # noqa: C901 - the class needs the engine's own names, which exist only while a set loads
    class RiscV(Set):
        sizes = (16, 32)

        def __init__(self):
            d = json.loads(gzip.decompress(DATA.read_bytes()))
            self.attr, self.arch, self.mc = d["attr"], "riscv64", mc
            super().__init__(document(d))

        def ask(self, args, text):
            r = mc(["-triple=riscv64", f"-mattr={self.attr}", "-M", "no-aliases", "-show-inst", "-show-encoding", *args], text + "\n")
            op, code = re.search(r"<MCInst #\d+ (\w+)", r.stdout), re.search(r"encoding: \[([^\]]*)\]", r.stdout)
            if not op or not code:
                why = next((re.sub(r"^.*?error: ", "", x) for x in r.stderr.splitlines() if "error:" in x), "")
                return None, None, "", why
            printed = next((x for x in r.stdout.splitlines() if x.strip() and not x.strip().startswith((".", "#", "<"))), "")
            return op[1], re.sub(r"0x|[,\s]", "", code[1]), re.split(r"\s*#+ (?:encoding|<MCInst)", printed)[0].strip().replace("\t", " "), ""

        def taken(self, op, code, text):
            if op not in self.place:
                raise Refused(f"LLVM reads that as {text}, which isn't in this atlas.")
            id, f = self.place[op]
            word, parts = int.from_bytes(bytes.fromhex(code), "little"), []
            for p in f["parts"]:
                shown = []
                for x in p["fields"]:
                    v = 0
                    for b in x.get("bits") or range(x["low"] + x["width"] - 1, x["low"] - 1, -1):
                        v = v << 1 | word >> b & 1
                    say = x.get("values", {}).get(str(v)) or means(x, v)
                    if x["name"] == "imm":                          # as it is written: with its sign, and in bytes where it counts in steps
                        size, step = len(x.get("bits", [])) + x.get("width", 0), int(re.sub(r"\D", "", x.get("say", "")) or 1)
                        n = (v - (1 << size) if x.get("signed") and v >> size - 1 else v) * step
                        say = str(n) if n != v else ""
                    shown.append({**x, "value": v, **({"means": say} if say else {})})
                parts.append({**p, "code": code, "fields": shown})
            regs = list(re.findall(r"\b(?:zero|ra|sp|gp|tp|[tasx]\d+|f[tas]?\d+|v\d+)\b", text))
            was = list(re.findall(r"\b(?:zero|ra|sp|gp|tp|[tasx]\d+|f[tas]?\d+|v\d+)\b", f["text"]))
            swap = dict(zip(was, regs)) if len(was) == len(regs) else {}
            state = [{**s, "name": swap.get(s["name"], s["name"]) if not s.get("implicit") else s["name"]} for s in f.get("state", [])]
            return {"set": self.id, "id": id, "form": op, "text": text, "code": code, "say": self.kept[id]["say"], "state": state, "parts": parts}

        def read(self, code, prefer=None):
            n = 8 if int(code[:2], 16) & 3 == 3 else 4
            if len(code) < n:
                raise Refused(f"These bits start a RISC-V instruction of {n // 2} bytes, {n} hex digits.")
            op, _, text, _ = self.ask(["--disassemble"], " ".join("0x" + code[i:i + 2] for i in range(0, n, 2)))
            if not op:
                raise Refused("Those bits are no RISC-V instruction this atlas knows.")
            return self.taken(op, code[:n], text) | {"rest": code[n:]}

        def write(self, text):
            line = re.sub(r"\s*(#|//|;).*", "", re.sub(r"^\s*[\w.$]+:\s+", "", text)).strip()
            if not line or line.startswith(".") or len(line) > 300:
                raise Refused("Write one instruction, such as add a0, a1, a2")
            op, code, printed, why = self.ask([], line)
            if not op:
                raise Refused(f"RISC-V has no instruction written “{line}”" + (f": {why}." if why else "."))
            return self.taken(op, code, printed) | {"rest": ""}

        def split(self, code):
            n = 8 if int(code[:2], 16) & 3 == 3 else 4
            return [{"name": "word" if n == 8 else "half word", "code": code[:n], "order": "little", "fields": []}]

        def likely(self, text):
            return 3 if re.search(r"[\s,(](zero|ra|a[0-7]|t[0-6]|s\d+|f[ast]\d+)\b(?!\.)", text) and "%" not in text else 0.4

    return RiscV()


if __name__ == "__main__":
    sys.path.insert(0, str(HERE))
    build()
