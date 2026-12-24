"""The CPU's side of the instruction atlas: loads the data, puts this chip's timings beside LLVM's tables, and reads and writes one instruction.

book.py turns what is here into the documents isa/FORMAT.md describes. The data files are made by build.py (LLVM's forms, encodings and tables)
and measure.py (this chip's timings). Lines and hex go through the installed llvm-mc each time.
"""
from __future__ import annotations

import functools
import gzip
import json
import re
import subprocess
import threading
from collections import defaultdict
from pathlib import Path

from isa_engine import Refused as Unknown

from . import describe, measure, x86

HERE = Path(__file__).resolve().parent
DATA = HERE / "data"
MC = "/opt/homebrew/opt/llvm/bin/llvm-mc"
ARCHES = {"arm64": "ARM", "x86_64": "x86-64"}
FLAGS = {"NZCV": "flags", "EFLAGS": "flags", "FPCR": "float mode", "FPSR": "float status", "MXCSR": "float mode", "FPCW": "x87 mode", "FPSW": "x87 status", "FPMR": "8-bit float mode", "FFR": "first-fault register", "VG": "vector length", "SSP": "shadow stack pointer", "DF": "direction flag"}


CHIPS = {"apple-m3": "Apple M3", "neoverse-v3": "Arm Neoverse V3", "neoverse-v2": "Arm Neoverse V2", "neoverse-n2": "Arm Neoverse N2", "neoverse-n1": "Arm Neoverse N1", "neoverse-v1": "Arm Neoverse V1", "cortex-a55": "Arm Cortex-A55", "oryon-1": "Qualcomm Oryon",
         "sapphirerapids": "Intel Sapphire Rapids", "icelake-server": "Intel Ice Lake", "alderlake": "Intel Alder Lake", "lunarlake": "Intel Lunar Lake", "skylake-avx512": "Intel Skylake server", "skylake": "Intel Skylake", "haswell": "Intel Haswell", "znver4": "AMD Zen 4", "znver3": "AMD Zen 3", "znver2": "AMD Zen 2"}


# ---------------------------------------------------------------- loading

_lock = threading.Lock()


class Book:
    """One architecture's data, with the ways into it."""

    def __init__(self, arch):
        self.arch = arch
        path = DATA / f"{arch}.json.gz"
        if not path.exists():
            raise Unknown(f"The {ARCHES[arch]} data isn't built. Run: python3 cpu/isa/build.py")
        d = json.loads(gzip.decompress(path.read_bytes()))
        d["official"] = []
        for extra in sorted((DATA / "more").glob(f"{arch}*.json*")):
            overlay(d, json.loads(gzip.decompress(extra.read_bytes()) if extra.suffix == ".gz" else extra.read_text()))
        self.data, self.pages, self.forms = d, d["pages"], {f["op"]: f for f in d["forms"]}
        self.of = defaultdict(list)
        for f in d["forms"]:
            self.of[f["m"]].append(f)
        self.alias = {}
        for p, v in self.pages.items():
            for a in v.get("also", {}):
                self.alias.setdefault(a, []).append(p)
        self.c, self.by_c = d["c"], defaultdict(list)            # a form -> the C that becomes it, the shortest results first
        for i, (_, rows, *_rest) in enumerate(self.c):
            for op in {op for op, _ in rows}:
                self.by_c[op].append(i)
        for v in self.by_c.values():
            v.sort(key=lambda i: (len(self.c[i][1]), bool(self.c[i][3]), i))
        self.start = {m: max(fs, key=self.typical) for m, fs in self.of.items()}
        self.there = defaultdict(list)
        for i, (_, rows, _o) in enumerate(d["there"]):
            self.there[rows[0][0]].append(i)
        self.function = {}
        for i, (say, _, _, header, _) in enumerate(self.c):
            if header:
                self.function[re.search(r"(\w+)\(", say)[1]] = i


    def typical(self, f):
        """How well a form stands for its page: one this Mac runs, plain registers, no masks, common element types, the usual width."""
        text = f["text"]
        return (bool(here(self.arch, f)), "exact" not in f and "becomes" not in f, "{" not in text or self.arch == "arm64", len(f["ext"]) == 0 or f.get("enc") != "evex", "_NF" not in f["op"] and "_ND" not in f["op"] and "apx" not in f["ext"], "[" not in text, not re.search(r"\bmm\d", text),
                min(3, sum(1 for i in self.by_c[f["op"]] if len(self.c[i][1]) == 1 and not self.c[i][3])), not re.search(r"#|, -?\d+$", text), bool(re.search(r"[fi]32$", f["e"])), min(f["w"], 256), -len(f["ext"]), -len(text), f["op"])


def overlay(data, more):
    """Adds what a better source says. docs/CPU_ATLAS.md describes the file; nothing it says can remove a form or a measurement."""
    if more.get("arch") != data["arch"]:
        raise Unknown(f"An added data file is for {more.get('arch')}, not {data['arch']}.")
    by = {f["op"]: f for f in data["forms"]}
    for name, v in more.get("pages", {}).items():
        if name in data["pages"]:
            data["pages"][name].update({k: v[k] for k in ("say", "kind", "detail") if k in v}, source=more["source"])
    for op, v in more.get("official", {}).items():          # what a maker says about its own: laid beside LLVM's, except for an extension that is wrong
        if op in by:
            by[op]["official"] = {**v, "by": more["source"]["id"]}
            if "ext" in v:
                by[op]["ext"] = v["ext"]
    if "official" in more:
        data["official"].append(more["source"])
    for op, v in more.get("forms", {}).items():
        if op in by:
            by[op].update({k: v[k] for k in ("ext", "fields", "flags", "detail") if k in v}, source=more["source"])


@functools.lru_cache(None)
def _book(arch):
    return Book(arch)


def book(arch):
    with _lock:
        return _book(arch)


@functools.lru_cache(None)
def timings():
    """Every chip that was measured: [{chip, file, forms, ...}]. The one this Mac has is first."""
    mine, out = measure.chip(), []
    for f in sorted((DATA / "timing").glob("*.json")):
        d = json.loads(f.read_text())
        out.append({**d, "file": f.name, "here": d["chip"] == mine})
    return sorted(out, key=lambda d: not d["here"])


@functools.lru_cache(None)
def have():
    return frozenset(measure.has())


def here(arch, form):
    """Whether this Mac's chip runs a form itself: True, False, or None when this isn't an ARM Mac."""
    if not have():
        return None
    return arch == "arm64" and measure.runs(form, have())


# ---------------------------------------------------------------- numbers

def variant(form, word):
    """Which of measure.variants this word is: ":plain", ":mov" or ""."""
    bits, got = {n: b for n, b, *_ in form["fields"]}, ""
    for v in measure.variants(form):
        name = v["op"][len(form["op"]):]
        # a plain one has its shift and its kind of index; a mov also has the register that makes it one
        same = [n for n in ("amount", "extend") if n in bits and not (n == "extend" and "amount" in bits)]
        if name == ":mov":
            fixed = pull(word, bits["Rn"]) == (pull(word, bits["Rm"]) if "v" in form["op"] else 31)
        else:
            fixed = True
        if fixed and all(pull(word, bits[n]) == pull(v["word"], bits[n]) for n in same):
            got = name
    return got


def measured(form, arch):
    """[{chip, here, lat, each, uops, hard, unsure} or {chip, here, why}] for a form, or for one of its variants."""
    out = []
    if arch == "arm64":
        for t in timings():
            m = t["forms"].get(form["op"])
            if m:
                out.append({"chip": t["chip"], "here": t["here"], "date": t["date"], **m, **({"address": re.findall(r"[wx]\d+", " ".join(re.findall(r"\[([^\]]*)\]", form["text"])))} if set(form["is"]) & {"load", "store"} else {}), **({"stores": True} if form["is"] == ["store"] else {})})
    return out


def main_latency(m, core="P", atmost=False):
    """The latencies that say how long the result takes: for a load from the address to the data, and not the divider's second try with hard numbers."""
    if m.get("stores"):             # all it leaves in a register is a moved pointer
        return []
    return [x[core][0] for x in m["lat"] if core in x and bool(x.get("atmost")) == atmost and not x.get("data") and (x["from"] in m["address"] and x["to"] not in m["address"] if m.get("address") else True)]


def brief(form, arch):
    """The few numbers a table shows: [least latency, most, cycles each, micro-ops] on this Mac's fast cores, or None."""
    for m in measured(form, arch):
        if "why" in m:
            return None
        lat, some = main_latency(m), main_latency(m, atmost=True)
        return [min(lat) if lat else None, max(lat) if lat else None, m["each"].get("P", [None])[0], m["uops"].get("P"), min(some) if some and not lat else None]
    return None


def modelled(b, form):
    """LLVM's table for each chip: [{cpu, latency, each, uops, ports, early, same}]. early: inputs that may arrive later than the rest."""
    out = []
    uses = [o for o in form["ops"] if not o.get("def")]
    for cpu, i in form["t"].items():
        t, chip = b.data["timings"][i], b.data["chips"][cpu]
        row = {"cpu": cpu, "variants": {k: dict(zip(("latency", "each", "uops"), v[cpu])) | {"early": [], "ports": []} for k, v in form.get("ways", {}).items() if cpu in v}, "label": CHIPS.get(cpu, cpu), "same": chip["same"], "table": chip["table"]}
        if t is None:
            row["why"] = "LLVM's table has no entry for it"
        elif t[0] < 0:
            row["why"] = "LLVM's table leaves its latency out"
        else:
            latency, each, uops, lats, ports, early = t
            row |= {"latency": latency, "each": round(each, 3) if each is not None else None, "uops": uops, "ports": ports}
            if len(set(lats)) > 1:
                row["outputs"] = lats
            row["early"] = [[register(uses[n], form), max(0, latency - c)] for n, c in early if n < len(uses) and uses[n].get("is")]
        out.append(row)
    return out


NEAR = 0.25


def disagreement(b, form, arch="arm64"):
    """Where LLVM's table for this Mac's chip is far from what was measured: [[what, measured, LLVM's]]."""
    m = next((x for x in measured(form, arch) if "why" not in x), None)
    i = form["t"].get("apple-m3")
    t = b.data["timings"][i] if i is not None else None
    if ":" in form["op"]:
        t = form["ways"][":" + form["op"].split(":")[1]].get("apple-m3")
    if not m or not t or t[0] < 0:
        return []
    out = []
    lat = main_latency({**m, "lat": [x for x in m["lat"] if x["to"] != "flags"]})
    if lat and abs(max(lat) - t[0]) > max(1 - 1e-6, NEAR * max(lat)):
        out.append(["latency", max(lat), t[0]])
    each = m["each"].get("P")
    if each and t[1] is not None and not 1 / 1.3 < (t[1] / each[0] if each[0] else 1) < 1.3:
        out.append(["cycles each", each[0], round(t[1], 3)])
    return out


# ---------------------------------------------------------------- reading and writing

def register(o, form):
    """An operand's register as the example line writes it."""
    name = o.get("is")
    if not isinstance(name, str):
        return str(name)
    m = re.fullmatch(r"([WXBHSDQZP])(\d+)(_.*)?", name)
    if not m:
        return {"WZR": "wzr", "XZR": "xzr"}.get(name, name.lower())
    n = int(m[2])
    for cand in (f"{m[1].lower()}{n}", f"v{n}", f"pn{n}"):
        if re.search(rf"\b{cand}\b", form["text"]):
            parts = re.findall(r"[A-Z](\d+)", name)
            return cand if len(parts) == 1 else f"{cand} to {re.sub(r'[0-9]+', '', cand)}{parts[-1]}"
    return name.lower()


def flow(arch, form):
    """What it reads and writes, by name: {reads, writes} of [what, how]. how is "", "implicit" or "address"."""
    reads, writes, text = [], [], form["text"]
    inside = " ".join(re.findall(r"\[([^\]]*)\]", text))

    def add(where, what, how=""):
        if [what, how] not in where:
            where.append([what, how])
    for o in form["ops"]:
        if isinstance(o.get("is"), str):
            r = register(o, form)
            if o.get("def"):
                add(writes, r)
            elif o.get("class") == "SEGMENT_REG":
                continue
            else:
                add(reads, r, "address" if re.search(rf"\b{re.escape(r)}\b", inside) and not re.search(rf"\b{re.escape(r)}\b", re.sub(r"\[[^\]]*\]", "", text)) else "")
    for r in form["reads"]:
        add(reads, FLAGS.get(r, r.lower()), "implicit")
    for r in form["writes"]:
        add(writes, FLAGS.get(r, r.lower()), "implicit")
    if "load" in form["is"]:
        add(reads, "memory")
    if "store" in form["is"]:
        add(writes, "memory")
    return {"reads": reads, "writes": writes}


def needs(form):
    """The extensions as words: ["sve or sme", "bf16"]."""
    return [" or ".join(x).replace("+", " and ") if isinstance(x, list) else x.replace("+", " and ") for x in form["ext"]]


# ---------------------------------------------------------------- lines and hex, through llvm-mc

def mc(args, text):
    try:
        return subprocess.run([MC, *args], input=text, capture_output=True, text=True, timeout=20)
    except FileNotFoundError:
        raise Unknown("Reading a line or hex needs Homebrew's LLVM: brew install llvm") from None


def _encoding(said):
    m = re.search(r"encoding: \[([^\]]*)\]", said)
    if not m:
        return ""
    out = ""
    for x in m[1].split(","):
        x = x.strip().replace("'", "")
        if x.startswith("0b"):
            out += f"{int(x[2:].replace('A', '0'), 2):02x}"
        elif x.startswith("0x"):
            out += x[2:4]
        else:
            out += "00"
    return out


def assemble(arch, line):
    """(form's name, bytes as hex, the line as LLVM prints it) for one line of assembly."""
    if len(line) > 300 or "\n" in line or "%%" in line:         # one instruction: never a second statement, which could be a directive
        raise Unknown("Write one instruction, such as add x0, x1, x2")
    line = re.sub(r"^\s*\S+:\s+", "", re.split(r"\s*(?://|;|##)|\s+#(?![-\d])", line)[0]).strip()
    if not line or line.startswith("."):
        raise Unknown("Write one instruction, such as add x0, x1, x2")
    if arch == "arm64":
        tries = [["-triple=arm64-apple-macosx13", "-mattr=+all", "--output-asm-variant=0"], ["-triple=aarch64-linux-gnu", "-mattr=+all"]]
        text = line
    else:
        att = "%" in line or re.search(r"\$-?\w", line)
        tries, text = [["-triple=x86_64-linux-gnu", "--output-asm-variant=1"]], (".att_syntax\n" if att else ".intel_syntax noprefix\n") + line
    why = ""
    for t in tries:
        r = mc([*t, "-show-inst", "-show-encoding"], text + "\n")
        got = re.findall(r"<MCInst #\d+ (\w+)", r.stdout)
        if not r.returncode and got:
            printed = next((x for x in r.stdout.splitlines() if x.strip() and not x.strip().startswith((".", "//", "#", ";", "<"))), line)
            return got[0], _encoding(r.stdout), re.split(r"\s*(?://|;|##?) (?:encoding|<MCInst)", printed)[0].strip().replace("\t", " ")
        why = why or next((re.sub(r"^.*?error: ", "", x) for x in r.stderr.splitlines() if "error:" in x), "")
    raise Unknown(f"{ARCHES[arch]} has no instruction written “{line}”" + (f": {why}." if why else "."))


def disassemble(arch, code):
    """(form's name, the text, how many bytes it took) for hex bytes in memory order."""
    data = " ".join(f"0x{code[i:i + 2]}" for i in range(0, len(code), 2))
    args = ["-triple=arm64-apple-macosx13", "-mattr=+all", "--output-asm-variant=0"] if arch == "arm64" else ["-triple=x86_64-linux-gnu", "--output-asm-variant=1"]
    r = mc([*args, "--disassemble", "-show-inst", "-show-encoding"], data + "\n")
    m = re.search(r"<MCInst #\d+ (\w+)", r.stdout)
    enc = _encoding(r.stdout)
    if not m or not code.startswith(enc):
        return None
    text = next((x for x in r.stdout.splitlines() if x.strip() and not x.strip().startswith((".", "//", "#", "<"))), "")
    return m[1], re.split(r"\s*(?://|;|##?) (?:encoding|<MCInst)", text)[0].strip().replace("\t", " "), len(enc) // 2


def fields_of(form, word):
    """An ARM word's fields as the format has them, by Arm's names where it splits the bits as LLVM does, with those that say which instruction it is."""
    arm = form.get("official", {})
    names, out = arm.get("names", {}), [{"name": n, "low": low, "width": w, "value": v, "fixed": v} for n, low, w, v in arm.get("fixed", []) if word >> low & (1 << w) - 1 == v]
    for n, bits, k, *s in form["fields"]:
        v = pull(word, bits)
        out.append({"name": names.get(n, n), "bits": bits, "value": v, "means": means(form["ops"][k], v, n) or signed(v, bits, s), **({"signed": True} if s and s[0] else {})})
    return sorted(out, key=lambda f: -(f["bits"][0] if "bits" in f else f["low"] + f["width"] - 1))


def parts_of(code):
    """An x86 instruction's parts as the format has them. An empty list when the bytes don't come apart."""
    try:
        got = x86.parts(code)["parts"]
    except ValueError:
        return []
    out = []
    for p in got:
        n = len(p["hex"]) // 2
        number = p["name"] in ("displacement", "immediate")
        fields = [{"name": "value", "low": 0, "width": 8 * n, "value": (v := int.from_bytes(bytes.fromhex(p["hex"]), "little")), "means": signed(v, range(8 * n), True), "signed": True}] if number and n <= 6 else \
            [{"name": a, "low": lo, "width": hi - lo + 1, "value": v, "say": about.replace("; stored inverted", ""), **({"inverted": True} if "inverted" in about else {})} for a, hi, lo, v, about in p["fields"]]
        out.append({"name": p["name"], "code": p["hex"], "order": "little" if number else "big", "say": p["about"], "fields": fields})
    return out


def taken(arch, code, op=None, text=None):
    """One encoded instruction taken apart: {op, page, text, code, fields or parts, flow, variant, rest}."""
    b = book(arch)
    got = disassemble(arch, code)
    if not got and not op:
        raise Unknown("Those bits aren't an instruction LLVM knows." + (" Some patterns are reserved." if arch == "arm64" else ""))
    rest = ""
    if got:
        rest, code = code[got[2] * 2:], code[:got[2] * 2]
        if op is None or got[0] == op:
            op, text = got[0], got[1]
    form = b.forms.get(op)
    out = {"text": text, "code": code, "op": op, "page": form and form["m"], "rest": rest, "variant": ""}
    if arch == "arm64":
        word = int.from_bytes(bytes.fromhex(code), "little")
        out["fields"] = fields_of(form, word) if form else []
    else:
        out["parts"] = parts_of(bytes.fromhex(code))
    if form:
        page, shown = b.pages[form["m"]], text.split()[0]
        out["say"] = describe.ALIASES[shown][0] if shown in page.get("also", {}) and shown in describe.ALIASES else page["say"]
        out["variant"] = variant(form, word) if arch == "arm64" else ""
        out["flow"] = flow_of_line(arch, form, code, text)
    return out


def flow_of_line(arch, form, code, text):
    """flow() for this very line: ARM's operands are read back from the fields, x86's from the printed text."""
    f = flow(arch, form)
    if arch == "arm64" and code:
        word, swap = int.from_bytes(bytes.fromhex(code), "little"), {}
        for name, bits, k, *_ in form["fields"]:
            o = form["ops"][k]
            if o.get("class"):
                old = register(o, form)
                now = means(o, pull(word, bits), name)
                if now and " " not in old:
                    swap[old] = now if not old.startswith("v") else "v" + re.sub(r"\D", "", now) if re.search(r"\d", now) else now
        one = lambda rows: [[swap.get(x, x) if how != "implicit" else x, how] for x, how in rows]  # noqa: E731
        f = {"reads": one(f["reads"]), "writes": one(f["writes"])}
    elif arch == "x86_64":
        old, new = operands(form["text"]), operands(text)
        if len(old) == len(new):
            swap = dict(zip(old, new))
            one = lambda rows: [[swap.get(x, x) if how == "" else x, how] for x, how in rows if how != "address"] + ([[" + ".join(re.findall(r"\b(?:[re]?[a-ds][xi]|r\d+d?|[re][sbi]p|[re][sd]i|[xyz]mm\d+)\b", " ".join(re.findall(r"\[([^\]]*)\]", text)))), "address"]] if any(h == "address" for _, h in rows) and "[" in text else [])  # noqa: E731
            f = {"reads": one(f["reads"]), "writes": one(f["writes"])}
    return f


def operands(text):
    return [re.sub(r"\s*\{.*", "", x).strip() for x in re.sub(r"^(\{\w+\} )?\S+\s*", "", text).split(",")]


def pull(word, bits):
    v = 0
    for x in bits:
        v = v << 1 | word >> x & 1
    return v


def signed(v, bits, s):
    return str(v - (1 << len(bits))) if s and v >> len(bits) - 1 else ""


def means(o, v, name):
    """A field's value in words: a register, a condition, or nothing when the number says it all."""
    c = o.get("class", "")
    if name == "cond":
        return "eq ne hs lo mi pl vs vc hi ls ge lt gt le al nv".split()[v & 15]
    if name == "shift" and isinstance(o.get("is"), int):
        return ("lsl", "lsr", "asr", "ror")[v & 3]
    if name == "extend":
        return "uxtb uxth uxtw uxtx sxtb sxth sxtw sxtx".split()[v & 7] if v > 1 else ""
    for start, letter in (("GPR32", "w"), ("GPR64", "x"), ("tcGPR", "x"), ("FPR128", "q"), ("FPR64", "d"), ("FPR32", "s"), ("FPR16", "h"), ("FPR8", "b"), ("ZPR", "z"), ("PPR", "p"), ("PNR", "pn")):
        if c.startswith(start):
            if letter in "wx" and v == 31:
                return ("wsp" if letter == "w" else "sp") if "sp" in c else letter + "zr"
            if letter == "z" and re.match(r"ZPR\d?Mul", c):
                m = re.match(r"ZPR(\d?)Mul(\d)", c)
                return f"z{v * int(m[2]) + (16 if c.endswith('Hi') else 0)}"
            return f"{letter}{v + (8 if '8to15' in c else 0)}"
    return ""


# ---------------------------------------------------------------- names

CC = "o no b ae e ne be a s ns p np l ge le g c nc nae nb z nz na nbe pe po nge nl ng nle"


def resolve(arch, name):
    """The page a name leads to: itself, the page of the alias (cmp is on subs), or of its condition (jne is on jcc). None if there is none."""
    b, name = book(arch), name.lower()
    if name in b.pages:
        return name
    if name in b.alias:
        return max(b.alias[name], key=lambda p: b.pages[p]["n"])
    if arch == "arm64":
        m = re.fullmatch(r"(bc?)\.\w\w", name)
        name = m[1] + ".cond" if m else name.split(".")[0]
        return name if name in b.pages else max(b.alias[name], key=lambda p: b.pages[p]["n"]) if name in b.alias else None
    cc = CC.replace(" ", "|")
    for rx, to in ((rf"j({cc})", "jcc"), (rf"set({cc})", "setcc"), (rf"cmov({cc})[wlq]?", "cmovcc"), (rf"ccmp({cc}|t|f)", "ccmpcc"), (rf"ctest({cc}|t|f)", "ctestcc"), (rf"cmp({cc})xadd", "cmpccxadd")):
        if re.fullmatch(rx, name):
            return to
    m = re.fullmatch(r"(v?cmp)\w+?(ps|pd|ph|ss|sd|sh)", name) or re.fullmatch(r"(vpcmp|vpcom)[a-z]+?(u?[bwdq])", name)
    if m and m[1] + m[2] in b.pages:
        return m[1] + m[2]
    for cut in (name[:-1], name[:-2]):                      # AT&T's size letters: addl, movzbl
        if cut in b.pages and re.fullmatch(r"[bwlq]{1,2}", name[len(cut):]):
            return cut
    return None


# What a person may type -> what the descriptions say. Used by the shared search.
SAME = {"popcount": "counts the bits", "rotate": "rotates", "shuffle": "rearrange", "permute": "rearrange", "saturating": "stopping at", "saturate": "stopping at", "horizontal": "add across", "barrier": "ahead of|every earlier memory", "fence": "ahead of|every earlier memory", "fused": "rounded once", "fma": "rounded once", "swap": "swap", "byteswap": "order of the bytes", "endian": "order of the bytes",
        "carryless": "without carries", "clmul": "without carries", "reciprocal": "1/", "average": "average", "interleave": "interleave", "deinterleave": "separate", "broadcast": "into every", "splat": "into every", "narrow": "narrow", "widen": "widen", "select": "picks|by a condition", "conditional": "condition", "cas": "still holds", "compare-and-swap": "still holds", "sqrt": "square root", "reduce": "reduces a whole", "prefetch": "used soon",
        "call": "calls", "return": "returns", "jump": "jump", "branch": "jump|branch", "absolute": "absolute", "fast": "", "int": "integer", "float": "float", "add": "add", "subtract": "subtract", "minus": "subtract", "times": "multipl", "multiply": "multipl", "divide": "divi", "division": "divi", "negate": "negate", "mask": "mask|predicate", "dot": "dot product|each group|adds both products", "product": "product", "lookup": "look", "table": "table"}


# ---------------------------------------------------------------- what goes with it

def timed(arch, f):
    """The variants of a form that have a measurement of their own."""
    return [v for v in measure.variants(f) if any("why" not in m for m in measured(v, arch))] if arch == "arm64" else []


def equivalents(b, forms, most=6):
    """The other architecture's instructions for the same C, compiled for both: [{name, text, c, rows, n}], single instructions first."""
    other = "x86_64" if b.arch == "arm64" else "arm64"
    o, got = book(other), {}
    for f in forms:
        for i in b.by_c[f["op"]]:
            say, rows, there, *_ = b.c[i]
            if len(rows) == 1 and there and len(there) <= 4:
                key = tuple(o.forms[op]["m"] if op in o.forms else op for op, _ in there)
                g = got.setdefault(key, {"names": list(key), "rows": [t for _, t in there], "c": say, "mine": rows[0][1], "n": 0})
                g["n"] += 1
        for i in b.there[f["op"]]:
            say, rows, there = b.data["there"][i]
            key = (o.forms[there[0][0]]["m"],) if there[0][0] in o.forms else (there[0][0],)
            g = got.setdefault(key, {"names": list(key), "rows": [there[0][1]], "c": say, "mine": rows[0][1], "n": 0})
            g["n"] += 1
    return [g | {"arch": other} for g in sorted(got.values(), key=lambda g: (len(g["names"]) - min(g["n"], 8) / 4, -g["n"]))[:most]]


# Pairs that no single line of C can show, since a compiler writes them together with something else. Chosen by us, by what they do.
PAIRS = """subs cmp|subs sub|ands test|b.cond jcc|b jmp|bl call|blr call|br jmp|ret ret|csel cmovcc|csinc setcc|cbz test|cbnz test|tbz bt|tbnz bt|ccmp ccmpcc|fcmp ucomiss|fcmp ucomisd|fcsel vblendvps|adrp lea|adr lea|mov mov|movk mov|orr or|ldr mov|str mov|ldp pop|stp push|ldrb movzx|ldrh movzx|ldrsb movsx|ldrsh movsx|ldrsw movsxd
sdiv idiv|udiv div|adc adc|adcs adc|sbc sbb|sbcs sbb|smulh imul|umulh mulx|ubfx bextr|extr shrd|rev bswap|cnt popcnt|clz lzcnt|ldar mov|stlr mov|ldaddal xadd|casal cmpxchg|swpal xchg|caspal cmpxchg16b|ldxr cmpxchg|stxr cmpxchg|dmb mfence|dsb mfence|isb serialize|sb lfence|prfm prefetcht0|hint pause|hint nop|svc syscall|mrs rdmsr|msr wrmsr|brk int3|udf ud2|wfet tpause
tbl pshufb|tbl vpermb|ext palignr|zip1 punpcklbw|zip2 punpckhbw|trn1 unpcklps|bsl vpternlogd|bsl pblendvb|dup vpbroadcastd|ld1r vbroadcastss|umov pextrd|smov pextrw|ins pinsrd|uaddlv psadbw|addv phaddd|addp phaddd|faddp haddps|sdot vpdpbssd|udot vpdpbuud|usdot vpdpbusd|bfdot vdpbf16ps|smmla tdpbssd|fmopa tdpfp16ps|smopa tdpbssd|pmull pclmulqdq|aese aesenc|aesd aesdec|aesmc aesenc|aesimc aesimc|crc32cx crc32|sha256h sha256rnds2|sha1c sha1rnds4
frecpe rcpps|frsqrte rsqrtps|fcvtzs cvttss2si|fcvtzs cvttps2dq|scvtf cvtsi2ss|scvtf cvtdq2ps|fcvt cvtss2sd|fcvtl vcvtph2ps|fcvtn vcvtps2ph|fmov movd|fmov movq|frintm roundps|fcmla vfmaddcph|cmtst vptestmd|match pcmpistrm|compact vpcompressd|ld1w vpgatherdd|st1w vpscatterdd|cpyfp movsb|setp stosb|paciasp endbr64|bti endbr64|mrs rdtsc|mrs rdpmc|gcspushm wrssq|smstart ldtilecfg|zero tilezero"""
PAIRS = [tuple(x.split()) for x in PAIRS.replace("\n", "|").split("|")]


# Whole ARM families, first match only. Read from ARM to x86 alone: the other way each would list dozens.
FAMILIES = [(re.compile(f"(?:{a})$"), b.split()) for a, b in (
    ("casp.*", "cmpxchg16b"), ("cas.*", "cmpxchg"), ("swp.*", "xchg"), ("ldadd.*", "xadd"), ("ldset.*", "or"), ("ldclr.*", "and"), ("ldeor.*", "xor"),
    ("ld[su](max|min).*|st?l?xp|lda?x[rp][bh]?|stl?x[rp][bh]?", "cmpxchg"),
    ("lda(p?u?r|pur)s[bhw]|ldt?u?rs[bhw]|ldpsw", "movsx movsxd"), ("lda(p?u?r|pur)[bh]|ldt?u?r[bh]|ldlar[bh]", "movzx"), ("ldapu?r|ldt?u?r|ldlar|st(l?l?u?r|tr)[bh]?", "mov"), ("ldnp", "movntdqa"), ("stnp", "movntdq movntps"),
    ("cmeq", "pcmpeqd"), ("cmgt|cmge|cmlt|cmle", "pcmpgtd"), ("cmh[is]", "vpcmpud"), ("fcm(eq|g[te]|l[te])|fac(ge|gt)", "cmpps"), ("fcmpe", "comiss"), ("fccmpe?", "ccmpcc"), ("ccmn", "ccmpcc"),
    ("fmaxv?p?", "maxps"), ("fminv?p?", "minps"), ("fmaxnmp?v?|fminnmp?v?", "vminmaxps"), ("[su]max[pv]", "pmaxsw pmaxuw"), ("uminv", "phminposuw"), ("[su]min[pv]", "pminsw pminuw"),
    ("sqxtn2?", "packssdw"), ("sqxtun2?", "packusdw"), ("uqxtn2?", "vpmovusdw"), ("(sq|uq|sqr|uqr|r)?shrn2?|sqr?shrun2?", "vpmultishiftqb vpmovdw"), ("sshl", "vpsllvd vpsravd"), ("ushl", "vpsllvd vpsrlvd"), ("[su]shll2?|shll2?", "pmovzxbw"), ("sri|sli", "vpshldd"),
    ("smull2?", "pmuldq"), ("umull2?", "pmuludq"), ("sqr?dmulh", "pmulhrsw"), ("pmull2", "pclmulqdq"), ("fnmul", "mulss"), ("fnmadd", "vfnmsub231ss"), ("[su]msubl", "imul"), ("[su]ml[as]l2?", "pmaddwd"), ("sudot", "vpdpbsud"), ("bfmlal[bt]", "vdpbf16ps"),
    ("urhadd", "pavgb"), ("[su]aba?d?l?2?|[su]abdl2?|saba", "psadbw"), ("[su]adalp|[su]addlp", "pmaddwd"), ("saddlv", "psadbw"), ("adds", "add"), ("bics", "andn"), ("bit", "vpternlogd"), ("eor3|bcax", "vpternlogd"), ("xar", "vprolq"), ("rax1", "vprolq"),
    ("fcadd", "addsubps"), ("csinv|csneg", "cmovcc"), ("fcvt[anmp][su]", "cvtss2si"), ("fjcvtzs", "cvttsd2si"), ("bfcvtn?2?", "vcvtneps2bf16"), ("frint(32|64)[xz]", "roundps"), ("crc32c[bhw]", "crc32"),
    ("sha1h", "sha1nexte"), ("sha1[mp]", "sha1rnds4"), ("sha1su0", "sha1msg1"), ("sha1su1", "sha1msg2"), ("sha256h2", "sha256rnds2"), ("sha256su0", "sha256msg1"), ("sha256su1", "sha256msg2"), ("sha512h2?", "vsha512rnds2"), ("sha512su0", "vsha512msg1"), ("sha512su1", "vsha512msg2"),
    ("tbx", "vpermi2b"), ("ld[234]", "vpgatherdd"), ("ld[234]r", "vpbroadcastd"), ("retaa|retab", "ret"), ("blra.*", "call"), ("bra.*", "jmp"), ("hvc", "vmcall"), ("eret.*", "iretq"), ("mrrs", "rdmsr"), ("msrr", "wrmsr"), ("cfinv", "cmc"), ("setf8|setf16|rmif", "sahf"))]


def by_meaning(arch, name):
    """The other architecture's pages we paired with this one by hand: [name, ...]."""
    i, other = (0, "x86_64") if arch == "arm64" else (1, "arm64")
    out = []
    for p in PAIRS:
        if p[i] == name:
            to = resolve(other, p[1 - i])
            if to and to not in out:
                out.append(to)
    if not out and arch == "arm64":
        out = next(([resolve(other, x) for x in names] for rule, names in FAMILIES if rule.match(name)), [])
    return out


def c_of(b, ops, most):
    """C that becomes these forms, simplest first: [{c, rows, one, header, needs}]."""
    out, seen = [], set()
    for i in sorted({i for op in ops for i in b.by_c[op]}, key=lambda i: (len(b.c[i][1]), bool(b.c[i][3]), i)):
        say, rows, _, header, need = b.c[i]
        if say not in seen:
            seen.add(say)
            out.append({"c": say, "rows": [t for _, t in rows], "header": header, "needs": need})
    plain, fns = [x for x in out if not x["header"]], [x for x in out if x["header"]]
    return {"plain": plain[:most], "functions": fns[:most], "more": max(0, len(plain) - most) + max(0, len(fns) - most)}


def differences():
    """Every measured ARM form where LLVM's table for this chip is far off: [[op, text, what, measured, LLVM's]]."""
    b = book("arm64")
    return [[f["op"], f["text"], *d] for g in b.data["forms"] for f in [g, *timed("arm64", g)] for d in disagreement(b, f)]
