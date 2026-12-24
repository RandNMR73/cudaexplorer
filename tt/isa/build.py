"""Gather what the atlas says of every Tensix instruction, from sources that can be read again, and check them against each other.

    python3 tt/isa/build.py            needs ttsim and the docs from `explorer.py tt-setup`; fetches about 700 headers of tt-metal once

Encodings come from three places: the docs' diagrams, ttsim's table and tt-metal's macros. Units, timings and the settings an instruction
reads come from the docs, and the calls that lead to it from tt-metal's headers. words.py and rules.py are written by hand.
"""
import ast
import collections
import json
import re
import subprocess
import sys
import tempfile
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parent), str(HERE)]
import convert  # noqa: E402
import rules  # noqa: E402
import ttcore  # noqa: E402
import words  # noqa: E402

METAL = {"repo": "https://github.com/tenstorrent/tt-metal.git", "tag": "v0.84.0"}
DOCS = ttcore.HOME / f"tt-isa-{ttcore.DOCS['commit'][:12]}"
PAGES = DOCS / "TensixTile/TensixCoprocessor"
ARCH = {"wh": "wormhole_b0", "bh": "blackhole"}
# ttsim's table uses newer names for some instructions. The docs and tt-metal agree with each other, so their names are the pages'.
SIM = {**{f"{a}DMAREG": f"{a}GPR" for a in ("ADD", "BITWOP", "CMP", "MUL", "SUB", "SHIFT", "SET")}, "SFPSTOCHRND": "SFP_STOCH_RND"}
METAL_NAME = {"SFPSTOCHRND": "SFP_STOCH_RND"}      # the one name where tt-metal follows ttsim
PARTS = {"UNPACR": ("UNPACR_Regular", "UNPACR"), "RMWCIB": ("RMWCIB",)}
UNITS = {"Vector": "Vector Unit", "Matrix": "Matrix Unit", "Scalar": "Scalar Unit", "Configuration": "Configuration Unit", "Sync": "Sync Unit",
         "Unpacker": "Unpackers", "Packer": "Packers", "Miscellaneous": "Miscellaneous Unit", "Mover": "Mover"}
LEGACY = {"MFCONV3S1", "CONV3S1", "CONV3S2", "APOOL3S1", "APOOL3S2", "MPOOL3S1", "MPOOL3S2"}


def text(page):
    file = PAGES / f"{page}.md"
    return file.read_text() if file.exists() else ""


# ---------------------------------------------------------------- encodings

def diagrams():
    """The docs' encodings: {name: [(low bit, width, text)]}, read as data and not run."""
    out = {}
    for n in ast.walk(ast.parse((DOCS / "Diagrams/Src/Bits32.py").read_text())):
        if isinstance(n, (ast.Assign, ast.AnnAssign)) and isinstance(n.value, ast.Dict):
            for key, v in zip(n.value.keys, n.value.values):
                if isinstance(v, ast.Call) and getattr(v.func, "id", "") == "diagram" and isinstance(key, ast.Constant):
                    out[key.value] = [tuple(ast.literal_eval(e) for e in a.elts[:3]) for a in v.args]
    return out


def number(s):
    return int(s, 0) if re.fullmatch(r"0x[0-9a-fA-F]+|\d+", s) else None


def documented(name, chip, drawn):
    used = [m for p in PARTS.get(name, (name,)) for m in re.findall(r"Bits32_(\w+)\.svg", text(p))]
    used = [u for u in dict.fromkeys(used) if not re.search(r"_Quasar|^(ELW\w+|MVMUL)DI$", u) and u in drawn]      # those are Quasar's
    forms = []
    for u in used:
        if (u.endswith("_BH") and chip == "wh") or (chip == "bh" and u + "_BH" in used):
            continue
        fields = [{"name": t, "low": lo, "width": w, **({"value": number(t)} if number(t) is not None else {})} for lo, w, t in drawn[u] if t and lo != 24]
        opcode = next((number(t) for lo, _, t in drawn[u] if lo == 24), None)
        forms.append({"name": u.removesuffix("_BH"), "opcode": opcode, "fields": sorted(fields, key=lambda f: -f["low"])})
    return forms


def macros(chip, tree):
    t = (tree / f"tt_metal/tt-llk/tt_llk_{ARCH[chip]}/common/inc/ckernel_ops.h").read_text().replace("\\\n", " ")
    out, wide = {}, {m[1]: dict(re.findall(r"is_valid\((\w+), (\d+)\)", m[2])) for m in re.finditer(r"#define TT_(\w+)_VALID\([^)]*\)(.*)", t)}
    for m in re.finditer(r"#define TT_OP_(\w+)(?:\(([^)]*)\))?\s+TT_OP\((0x[0-9a-fA-F]+),(.*)", t):
        low = {a: int(s) for a, s in re.findall(r"\(\((\w+)\)\s*<<\s*(\d+)\)", m[4])}
        args = [a.strip() for a in (m[2] or "").split(",") if a.strip()]
        out[m[1]] = {"opcode": int(m[3], 16), "args": [{"name": a, "low": low[a], "width": int(wide[m[1]][a])} for a in args if a in low]}
    return out


def bits(fields):
    return sum((1 << f["width"]) - 1 << f["low"] for f in fields)


def compare(docs, sim, macro):
    """What the sources disagree about, as sentences. Splitting the same bits differently isn't a disagreement."""
    out = []
    codes = {"the documentation": {f["opcode"] for f in docs} or None, "ttsim": {sim["opcode"]}, "tt-metal": {macro["opcode"]} if macro else None}
    known = {k: v for k, v in codes.items() if v}
    if len(set(map(frozenset, known.values()))) > 1:
        out.append("The opcodes differ: " + ", ".join(f"{k} {', '.join(hex(x) for x in v)}" for k, v in known.items()) + ".")
    if docs and sim["fields"]:
        a, b = 0, bits(sim["fields"])
        for f in docs:
            a |= bits(f["fields"])
        for extra, who, other in ((a & ~b, "The documentation", "ttsim"), (b & ~a, "ttsim", "the documentation")):
            if extra:
                out.append(f"{who} names bits that {other} doesn't: {ranges(extra)}.")
    elif docs and any(f["fields"] for f in docs):
        out.append("ttsim's table has no fields for this one.")
    return out


def ranges(mask):
    on = [i for i in range(32) if mask >> i & 1]
    runs = []
    for i in on:
        if runs and runs[-1][1] == i - 1:
            runs[-1][1] = i
        else:
            runs.append([i, i])
    return ", ".join(str(a) if a == b else f"{b}:{a}" for a, b in runs)


# ---------------------------------------------------------------- the docs' tables

def timings():
    """{name: [{cycles, per_cycle, chips, source}]}, from the docs' tables. "≥" and "≤" stay, and a gap in the docs is a gap here."""
    out = collections.defaultdict(list)

    def add(cell, cycles, rate, page):
        chips = ["bh"] if "(Blackhole" in cell.replace("&nbsp;", " ") else ["wh"] if "(Wormhole)" in cell else ["wh", "bh"]
        if "(Quasar)" in cell or not (cycles or rate):
            return
        clean = lambda s: re.sub(r"\s*cycles?|\(.\)|&nbsp;|\*", " ", s).replace("½", "0.5").strip()  # noqa: E731
        cycles, rate = (x if re.search(r"\d", x) else "" for x in (cycles, rate))       # SFPLOADMACRO's latency is "Complex"
        for name in dict.fromkeys(re.findall(r"`([A-Z][A-Z0-9_]+)`", cell)):
            row = {"cycles": clean(cycles) or None, "per_cycle": clean(rate) or None, "chips": chips, "source": page}
            if row not in out[name]:
                out[name].append(row)

    for page, columns in (("MatrixUnit", (2, 1)), ("VectorUnit", (2, 1)), ("ConfigurationUnit", (1, 2)), ("ScalarUnit", (2, None))):
        for head, body in tables(text(page)):
            if head[0].startswith("Instruction") and len(head) > 2 and re.search("atency|cycles", " ".join(head)) and "Fidelity" not in " ".join(head):
                for row in body:
                    add(row[0], row[columns[0]], row[columns[1]] if columns[1] else "", page)
    for name, (cycles, rate, page) in words.TIMING.items():
        out[name] = [{"cycles": cycles, "per_cycle": rate, "chips": ["wh", "bh"], "source": page}]
    return out


def tables(t):
    for block in re.findall(r"(?:^\|.*\n)+", t, re.M):
        rows = [[c.strip() for c in re.split(r"(?<!\\)\|", line.strip().strip("|"))] for line in block.splitlines()]
        yield rows[0], rows[2:]


def unit(name):
    for page in PARTS.get(name, (name,)):
        m = re.search(r"\*\*Backend execution unit:\*\*(.*)", text(page))
        if m and m[1].strip() != "None":
            part = re.search(r"(\w+) sub-unit", m[1])
            return next(u for k, u in UNITS.items() if re.search(rf"\b{k}", m[1], re.I)) + (f", {part[1]} part" if part else "")
    front = {"MOP": "MOP Expander", "MOP_CFG": "MOP Expander", "REPLAY": "Replay Expander", "NOP": "Miscellaneous Unit"}
    return front.get(name) or ("Matrix Unit" if name in LEGACY else None)


def settings(name):
    """The settings the docs' model of this instruction names, Quasar's aside."""
    code = "\n".join(re.findall(r"```c\n(.*?)```", "".join(text(p) for p in (*PARTS.get(name, (name,)), *SAME.get(name, ()))), re.S))
    code = re.sub(r"//[^\n]*", "", code)
    found = set(re.findall(r"(?:ConfigState|Config\[\w+\]|ThreadConfig\[\w+\]|LaneConfig(?:\[\w+\])?)\.([A-Z]\w+)", code))
    return sorted(f for f in found if "DVALID_CTRL" not in f and "PACKER" not in f and "UNPACKER" not in f)


# These pages describe the instruction as another one with a difference, so its settings are the other's.
SAME = {"DOTPV": ("MVMUL",), "GAPOOL": ("MVMUL",), "ELWSUB": ("ELWADD",), "MOVDBGA2D": ("MOVA2D",), "SFPADD": ("SFPMAD",), "SFPMUL": ("SFPMAD",), "SFPLOADMACRO": ("SFPLOAD",)}


# ---------------------------------------------------------------- the calls that lead to it

def fetch(home):
    """tt-metal's low-level kernels and compute API at the pinned tag: headers only, once."""
    tree = home / f"tt-metal-{METAL['tag']}-headers"
    if (tree / "done").exists():
        return tree
    api = f"https://api.github.com/repos/tenstorrent/tt-metal/git/trees/{METAL['tag']}?recursive=1"
    listing = json.load(urllib.request.urlopen(api, timeout=60))
    if listing.get("truncated"):
        sys.exit("GitHub cut the list of tt-metal's files short, so this would miss some.")
    want = [x["path"] for x in listing["tree"] if re.match(r"tt_metal/(tt-llk/tt_llk_(wormhole_b0|blackhole)|hw/ckernels/(wormhole_b0|blackhole)|hw/inc/api/compute)/.*\.h$", x["path"])]
    with tempfile.NamedTemporaryFile("w", suffix=".curl") as f:
        f.writelines(f'url = "https://raw.githubusercontent.com/tenstorrent/tt-metal/{METAL["tag"]}/{p}"\noutput = "{tree / p}"\n' for p in want)
        f.flush()
        subprocess.run(["curl", "-sf", "--create-dirs", "-Z", "--parallel-max", "24", "-K", f.name], check=True, timeout=300)
    (tree / "done").write_text(f"{len(want)} files\n")
    return tree


def reached(chip, tree):
    """{instruction: [{call, file, line, through}]}: compute API functions whose code, followed call by call, contains it.

    Template arguments aren't worked out, so a call may lead to the instruction in some configurations only."""
    root = tree / "tt_metal"
    files = [*root.glob(f"tt-llk/tt_llk_{ARCH[chip]}/**/*.h"), *root.glob(f"hw/ckernels/{ARCH[chip]}/**/*.h"), *root.glob("hw/inc/api/compute/**/*.h")]
    skip = {"if", "constexpr", "for", "while", "switch", "return", "sizeof", "__attribute__", "defined", "decltype", "alignas", "noexcept"}
    has, calls, where = collections.defaultdict(set), collections.defaultdict(set), {}
    for f in sorted(files):
        if f.name == "ckernel_ops.h" or "experimental" in f.parts:
            continue
        t = re.sub(r"//[^\n]*|/\*.*?\*/", lambda m: "\n" * m[0].count("\n"), f.read_text(errors="replace"), flags=re.S)
        t = re.sub(r'"(?:\\.|[^"\\\n])*"', '""', t)
        for m in re.finditer(r"\b(\w+)\s*\(([^;{}]*)\)\s*(?:const\s*)?(?:noexcept\s*)?\{", t):
            if m[1] in skip:
                continue
            i, depth = m.end(), 1
            while depth and i < len(t):
                depth += (t[i] == "{") - (t[i] == "}")
                i += 1
            body = t[m.end():i]
            api = "api/compute" in f.as_posix()
            if api or m[1] not in where:
                where[m[1]] = {"file": f.relative_to(tree).as_posix(), "line": t.count("\n", 0, m.start()) + 1, "api": api}
            has[m[1]] |= set(re.findall(r"\bTT(?:I_|_OP_|_)([A-Z][A-Z0-9_]+)\b", body))
            calls[m[1]] |= set(re.findall(r"\b([a-zA-Z_]\w+)\b(?=\s*(?:<[^;{}()]*>)?\s*\()", body)) | {x for call in re.findall(r"\bSFPU_\w+\(([^;]*);", body) for x in re.findall(r"\w+", call)}
    out = collections.defaultdict(dict)
    for start in sorted(k for k, w in where.items() if w["api"]):
        steps, queue = {start: 0}, collections.deque([start])
        while queue:
            x = queue.popleft()
            for op in has[x]:
                if start not in out[op]:
                    out[op][start] = {"call": start, "steps": steps[x], "through": x, "file": where[x]["file"], "line": where[x]["line"]}
            for y in sorted(calls[x]):
                if y in where and y not in steps and steps[x] < 8:
                    steps[y] = steps[x] + 1
                    queue.append(y)
    return {op: sorted(v.values(), key=lambda c: (c["steps"], c["call"].endswith("_init"), len(c["call"]), c["call"])) for op, v in out.items()}


# ---------------------------------------------------------------- together

def state(items, how):
    out = []
    for x in re.findall(r"(?:memory-mapped registers|unit status|Src bank owner|SrcB cache|exponent histogram|packer state|Dst row flags|flag stack|random state|"
                        r"fidelity phase|MOP settings|MOP mask|replay buffer|instruction RAM|wait gate|NoC overlay|\S+?)(?:!|(?=\s|$))", items):
        out.append({"name": x.rstrip("!"), "how": how, "implicit": x.endswith("!")})
    return out


def pick(calls, usual):
    """The usual calls first, then the shortest ways to it."""
    return sorted(calls, key=lambda x: x["call"] not in usual)[:6]


def build(home=None):
    tree, drawn, timing = fetch(home or ttcore.HOME), diagrams(), timings()
    audit = ttcore.audit()["chips"]
    sims = {c: {n: {"opcode": x["opcode"], "fields": [{"name": a, "low": lo, "width": hi - lo + 1} for a, hi, lo in x["args"]]} for n, x in ttcore.isa(c).items()} for c in ARCH}
    macro, used = {c: macros(c, tree) for c in ARCH}, {c: reached(c, tree) for c in ARCH}
    out = {}
    for name in sorted({*words.WORDS, *words.UNDOCUMENTED, *words.QUASAR_ONLY}):
        does, reads, writes, near = words.WORDS.get(name, (None, "", "", {}))
        page = PARTS.get(name, (name,))[0]
        # RMWCIB is four opcodes, one for each byte.
        spelled = [f"RMWCIB{i}" for i in range(4)] if name == "RMWCIB" else [name]
        chips = {}
        for c in ARCH:
            here = [s for s in spelled if SIM.get(s, s) in sims[c]]
            if not here:
                chips[c] = None
                continue
            sim, m = sims[c][SIM.get(here[0], here[0])], macro[c].get(METAL_NAME.get(here[0], here[0]))
            docs = [] if name in words.QUASAR_ONLY else documented(name, c, drawn)
            if name == "RMWCIB":
                docs = [{**f, "name": f"RMWCIB{i}", "opcode": sims[c][f"RMWCIB{i}"]["opcode"]} for i in range(4) for f in docs[:1]]
            verdict = audit[c].get(SIM.get(here[0], here[0]), {})
            chips[c] = {"opcodes": [sims[c][SIM.get(s, s)]["opcode"] for s in here], "encodings": {"docs": docs, "ttsim": sim["fields"], "tt-metal": m and m["args"]},
                        "disagree": [] if name == "RMWCIB" else compare(docs, sim, m), "macros": {s: [a["name"] for a in macro[c][s]["args"]] for s in (METAL_NAME.get(s, s) for s in here) if s in macro[c]},
                        "ttsim": {"state": verdict.get("state", "unread"), "as": SIM.get(here[0], here[0])},
                        "calls": pick([x for s in here for x in used[c].get(METAL_NAME.get(s, s), [])], words.USUAL.get(name, ())), "call_count": len({x["call"] for s in here for x in used[c].get(METAL_NAME.get(s, s), [])})}
        out[name] = {"does": does, "unit": unit(name), "page": page if text(page) and name not in words.QUASAR_ONLY else "MatrixUnit" if name in LEGACY else None,
                     "state": state(reads, "read") + state(writes, "write"), "settings": settings(name) if does else [], "timing": timing.get(name, []), "chips": chips,
                     "rules": [{"with": [x for x in ops.split() if x != name], "chips": list(on), "effect": e, "rule": r, "source": p, "order": o} for ops, on, e, r, p, o in rules.RULES if name in ops.split()],
                     "near": [{"isa": k, "op": v[0], "but": v[1]} for k, v in near.items()]}
    return {"ttsim": ttcore.TTSIM, "docs": ttcore.DOCS, "tt_metal": METAL, "instructions": out}


if __name__ == "__main__":
    d = build()
    ins = d["instructions"]
    line = lambda x: json.dumps(x, ensure_ascii=False)       # one line for each instruction, so a change is easy to see
    rows = ",\n".join(f"{line(k)}: {line(v)}" for k, v in d["instructions"].items())
    top = "".join(f"{line(k)}: {line(v)},\n" for k, v in d.items() if k != "instructions")
    (HERE / "facts.json").write_text(f'{{\n{top}"instructions": {{\n{rows}\n}}}}\n')
    print(len(ins), "instructions;", sum(bool(x["timing"]) for x in ins.values()), "with documented cycles;", sum(x["unit"] is None for x in ins.values()), "with no unit named")
    for c in ARCH:
        print(c, sum(x["chips"][c] is not None for x in ins.values()), "present;", sum(bool(x["chips"][c] and x["chips"][c]["calls"]) for x in ins.values()), "reached from the compute API")
        for n, x in ins.items():
            if x["chips"][c] and x["chips"][c]["disagree"]:
                print("  ", n, " ".join(x["chips"][c]["disagree"]))
    convert.write(d)
