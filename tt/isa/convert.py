"""The atlas pages: facts.json, the audit of ttsim and the notes on the RISC-V cores, in the shared format (isa/FORMAT.md).

    python3 tt/isa/convert.py          writes tensix.isa.json and riscv.isa.json; needs nothing but this folder. build.py runs it too

It adds no facts about the Tensix instructions, only their groups and the names of their nearest equivalents on a CPU.
"""
import json
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parent), str(HERE)]
import riscv  # noqa: E402
import ttcore  # noqa: E402

CHIP = {"bh": "blackhole", "wh": "wormhole"}                     # the explorer's own order: Blackhole first
CHIPS = [{"id": "blackhole", "title": "Blackhole"}, {"id": "wormhole", "title": "Wormhole"}]
BLOB = "https://github.com/tenstorrent/tt-isa-documentation/blob/" + ttcore.DOCS["commit"]

KINDS = {
    "matrix product": "MVMUL DOTPV",
    "element-wise": "ELWADD ELWSUB ELWMUL",
    "pooling": "GAPOOL GMPOOL",
    "source and Dst moves": "MOVA2D MOVDBGA2D MOVDBGB2D MOVB2D MOVB2A MOVD2A MOVD2B TRNSPSRCA TRNSPSRCB SHIFTXA SHIFTXB ZEROACC ZEROSRC",
    "source banks": "CLEARDVALID SETDVALID GATESRCRST",
    "unpack and pack": "UNPACR UNPACR_NOP PACR PACR_SETREG CLREXPHIST SETPKEDGOF",
    "counters and addresses": "SETRWC INCRWC SETIBRWC SETADC SETADCXX SETADCXY SETADCZW INCADCXY INCADCZW ADDRCRXY ADDRCRZW",
    "lane multiply and add": "SFPMAD SFPADD SFPMUL SFPADDI SFPMULI SFPMUL24 SFPLUT SFPLUTFP32 SFPARECIP",
    "lane integer and bits": "SFPIADD SFPAND SFPOR SFPXOR SFPNOT SFPSHFT SFPSHFT2 SFPLZ SFPABS",
    "lane float parts": "SFPEXEXP SFPEXMAN SFPSETEXP SFPSETMAN SFPSETSGN SFPDIVP2",
    "lane conversion": "SFPCAST SFPSTOCHRND",
    "lane compare and conditions": "SFPSETCC SFPGT SFPLE SFPENCC SFPPUSHC SFPPOPC SFPCOMPC",
    "lane load, store and move": "SFPLOAD SFPLOADI SFPLOADMACRO SFPSTORE SFPMOV SFPSWAP SFPTRANSP SFPCONFIG",
    "register arithmetic": "ADDDMAREG SUBDMAREG MULDMAREG BITWOPDMAREG SHIFTDMAREG CMPDMAREG SETDMAREG",
    "memory": "LOADIND LOADREG STOREIND STOREREG XMOV FLUSHDMA RSTDMA TBUFCMD",
    "atomics": "ATCAS ATINCGET ATINCGETPTR ATSWAP",
    "settings": "WRCFG RDCFG RMWCIB SETC16 CFGSHIFTMASK STREAMWRCFG REG2FLOP RESOURCEDECL",
    "waiting and semaphores": "STALLWAIT SEMWAIT SEMPOST SEMGET SEMINIT ATGETM ATRELM STREAMWAIT",
    "sequences": "MOP MOP_CFG REPLAY",
    "nothing": "NOP DMANOP SFPNOP",
    "left over from older chips": "CONV3S1 CONV3S2 MFCONV3S1 APOOL3S1 APOOL3S2 MPOOL3S1 MPOOL3S2 RAREB SETASHRMH SETASHRMH0 SETASHRMH1 SETASHRMV",
}
KIND = {n: k for k, names in KINDS.items() for n in names.split()}

UNITS = {"Matrix Unit": "Multiplies and adds blocks of SrcA and SrcB into Dst. TT-Metal calls it the FPU.", "Vector Unit": "32 lanes of 32 bits. TT-Metal calls it the SFPU.",
         "Vector Unit, MAD part": "Multiplies and adds.", "Vector Unit, simple part": "Integers, bits, comparisons and conversions.", "Vector Unit, round part": "Rounding, and moves between lanes.",
         "Vector Unit, load part": "Loads and constants.", "Scalar Unit": "Arithmetic on Tensix registers, and L1. TT-Metal calls it ThCon.", "Configuration Unit": "Reads and writes the settings.",
         "Sync Unit": "Holds threads back, with semaphores and mutexes.", "Miscellaneous Unit": "The address counters, and handing over a source bank.", "Unpackers": "L1 to SrcA, SrcB or Dst, changing the format.",
         "Packers": "Dst to L1, changing the format.", "Mover": "Copies within L1 in the background.", "MOP Expander": "Turns one instruction into a programmed loop, before any unit sees it.",
         "Replay Expander": "Records instructions and runs them again."}
STATES = {"Dst": "The rows where results go: 1,024 of 16 values in 16 bits, or half as many in 32", "SrcA": "The Matrix Unit's first input: two banks of 64 rows", "SrcB": "Its second input: two banks of 64 rows",
          "LReg": "The Vector Unit's registers, 32 lanes each", "LReg[7]": "It can hold register numbers, lane by lane", "LaneFlags": "Which lanes take part", "UseLaneFlagsForLaneEnable": "Whether the lane flags count",
          "LaneConfig": "The Vector Unit's own settings", "flag stack": "Lane flags saved by SFPPUSHC", "LoadMacroConfig": "The sequences that SFPLOADMACRO starts", "random state": "The Vector Unit's random numbers",
          "RWCs": "Row counters added to every address in SrcA, SrcB and Dst", "ADCs": "Address counters of the packers and unpackers", "ADDR_MOD": "How the row counters move on afterwards", "fidelity phase": "Which mantissa bits a multiplication uses",
          "GPRs": "64 registers of 32 bits for each thread", "config": "The settings that threads share or keep for themselves", "L1": "The tile's memory, 1,464 KB on Wormhole and 1,536 KB on Blackhole"}
# (what the documentation adds beside a number, or the case it is for)
WHY = {**dict.fromkeys(("MVMUL", "DOTPV", "GAPOOL", "ELWMUL"), "Each fidelity phase takes an instruction of its own"),
       **dict.fromkeys(("MOVD2A", "MOVA2D", "MOVDBGA2D", "MOVB2D", "MOVB2A"), "Only some Matrix Unit instructions can run in the meantime"),
       "ATINCGET": "It keeps the unit busy for at least 3 cycles, but few requests to L1 can be under way, so repeats are slower", "ATSWAP": "It keeps the unit busy for at least 3 cycles, but few requests to L1 can be under way, so repeats are slower"}
WHEN = {("SFPSHFT2", "2"): "moving values to the next lane", ("SFPCONFIG", "≤ 2"): "it changes a setting"}
SLOW = {"LOADIND", "LOADREG", "ATINCGET"}
# The nearest on a CPU, by the names the atlas has there.
CPU = {
    "ADD": "arm64/add", "CASA, LOCK CMPXCHG": "arm64/casa x86_64/cmpxchg", "LDADD, LOCK XADD": "arm64/ldadd x86_64/xadd", "AVX-512 VMOVDQU16 with a mask": "x86_64/vmovdqu16", "AND, ORR, EOR": "arm64/and arm64/orr arm64/eor",
    "CMP and CSET": "arm64/subs arm64/csinc", "NEON FADD": "arm64/fadd", "NEON FMLA": "arm64/fmla", "NEON FSUB": "arm64/fsub", "NEON FMAXV": "arm64/fmaxv", "LDR": "arm64/ldr", "MUL": "arm64/mul",
    "SME FMOPA, AMX TDPBF16PS": "arm64/fmopa x86_64/tdpbf16ps", "NOP": "arm64/hint x86_64/nop", "BFI": "arm64/bfxil", "MOVK": "arm64/movk", "NEON FABS, ABS": "arm64/fabs arm64/abs", "NEON AND": "arm64/and", "NEON FRECPE": "arm64/frecpe",
    "NEON SCVTF": "arm64/scvtf", "NEON FMUL by a power of two, AVX-512 VSCALEFPS": "arm64/fmul x86_64/vscalefps", "SVE PTRUE": "arm64/ptrue", "AVX-512 VGETEXPPS": "x86_64/vgetexpps", "AVX-512 VGETMANTPS": "x86_64/vgetmantps",
    "NEON FCMGT": "arm64/fcmgt", "NEON ADD, SUB": "arm64/add arm64/sub", "NEON FCMLE": "arm64/fcmle", "NEON LD2": "arm64/ld2", "NEON MOVI, DUP": "arm64/movi arm64/dup", "NEON CLZ": "arm64/clz",
    "NEON FMLA, AVX FMADD": "arm64/fmla x86_64/vfmadd231ps", "NEON MOV": "arm64/mov", "NEON FMUL": "arm64/fmul", "NEON MUL": "arm64/mul", "NEON NOT": "arm64/not", "NEON ORR": "arm64/orr", "NEON CMEQ, AVX-512 VPCMP": "arm64/cmeq x86_64/vpcmpd",
    "NEON BSL, x86 VPTERNLOG": "arm64/bsl x86_64/vpternlogd", "NEON USHL, SSHL": "arm64/ushl arm64/sshl", "NEON EXT, TBL": "arm64/ext arm64/tbl", "BFCVT": "arm64/bfcvt", "NEON ST2": "arm64/st2", "NEON FMIN, FMAX": "arm64/fmin arm64/fmax",
    "NEON TRN1, TRN2, ZIP1": "arm64/trn1 arm64/trn2 arm64/zip1", "NEON EOR": "arm64/eor", "LSL, LSR": "arm64/lsl arm64/lsr", "NEON EXT": "arm64/ext", "STR": "arm64/str", "SUB": "arm64/sub",
}
EFFECT = {"waits": "stalls", "old": "old", "breaks": "undefined"}
VERDICT = {"same": ("matches the docs", "good"), "partial": ("partly there", "partly"), "differs": ("differs", "bad"), "missing": ("not in ttsim", "bad"), "read": ("not compared", "unknown"), "unread": ("not audited", "unknown")}


def up(text):
    return text if text.startswith("tt") else text[:1].upper() + text[1:]          # ttsim and tt-metal keep their small letters


def chipped(per):
    """{chip: [entries]} as one list. What every chip that has the instruction says is said once; anything else names its chips."""
    out = []
    for x in {json.dumps(e, sort_keys=True): e for es in per.values() for e in es}.values():
        on = [c for c in per if x in per[c]]
        out.append(x if len(on) == len(per) else {**x, "chips": on})
    return out


def plain(rows, same):
    """An entry for one chip hides the one for all that is about the same thing. Where both are meant to stand, both name their chips."""
    about = lambda x: tuple(x.get(k) for k in same)  # noqa: E731
    named = {about(x) for x in rows if "chips" in x}
    return [x if "chips" in x or about(x) not in named else {**x, "chips": [c["id"] for c in CHIPS]} for x in rows]


# ---------------------------------------------------------------- one Tensix instruction

def number(text):
    """"≤ 1/12" -> (0.0833, None, "most"); "3 or 4" -> (3, 4, None)"""
    bound = {"≥": "least", "≤": "most"}.get(text[0])
    vals = [float(a) / float(b or 1) for a, b in re.findall(r"([\d.]+)(?:/([\d.]+))?", text)]
    vals = [int(v) if v == int(v) else v for v in vals]
    return vals[0], vals[1] if len(vals) > 1 else None, bound


def entry(what, value, high=None, bound=None, **more):
    return {"what": what, "value": value, **({"high": high} if high else {}), **({"bound": bound} if bound else {}), **{k: v for k, v in more.items() if v}, "source": "documented", "by": "docs"}


def times(name, x):
    per = {CHIP[c]: [] for c in CHIP if x["chips"][c]}
    for t in x["timing"]:
        more = {"ref": t["source"], "why": WHY.get(name), "when": WHEN.get((name, t["cycles"]))}
        rows = []
        if t["per_cycle"]:
            v, _, bound = number(t["per_cycle"])
            every = round(1 / v, 4)
            rows.append(entry("every", int(every) if every == int(every) else every, bound={"most": "least", "least": "most"}.get(bound), **more))
        if t["cycles"] and x["unit"] in ("Scalar Unit", "Miscellaneous Unit"):          # the docs give how long these keep the unit, which takes one at a time
            if not rows:
                rows.append(entry("every", *number(t["cycles"]), **more))
            if name in SLOW:
                rows.append({"what": "latency", "value": None, "why": "The value arrives in the register later, and nothing waits for it. Use STALLWAIT with condition C0"})
        elif t["cycles"]:
            rows.append(entry("latency", *number(t["cycles"]), **more))
        elif name == "SFPLOADMACRO":
            rows.append({"what": "latency", "value": None, "why": "It depends on the sequence it starts"})
        for c in t["chips"]:
            if CHIP[c] in per:
                per[CHIP[c]] += [r for r in rows if r not in per[CHIP[c]]]
    return plain(chipped(per), ("what", "when"))


def alike(theirs, fields, loose):
    """Whether every field of theirs is one of these. tt-metal's widths (loose) are only the room up to its next argument, so a wider one is the same unless it runs over another field."""
    at = {f["low"]: f for f in fields}
    return all(t["low"] in at and "value" not in at[t["low"]] and (at[t["low"]]["width"] == t["width"] or loose and at[t["low"]]["width"] <= t["width"] and not any(t["low"] < low < t["low"] + t["width"] for low in at)) for t in theirs)


def field(f, others=()):
    """One field. The docs give a fixed one no name but its value, so it is called by its bits."""
    fixed = "value" in f
    at = f"bit {f['low']}" if f["width"] == 1 else f"bits {f['low'] + f['width'] - 1}-{f['low']}"
    said = {}
    for who, name in others:
        if name.lower() != f["name"].lower():
            said.setdefault(name, []).append(who)
    say = "; ".join(f"{n} in {' and '.join(w)}" for n, w in said.items())
    return {"name": at if fixed else f["name"].removesuffix(" (signed)"), **({"signed": True} if f["name"].endswith(" (signed)") else {}), "low": f["low"], "width": f["width"], **({"fixed": f["value"]} if fixed else {}), **({"say": say} if say and not fixed else {})}


def forms_on(name, x):
    """[(id, by, fields)] for one chip. ttsim's or tt-metal's reading is a form of its own only where it splits the bits another way."""
    e, out = x["encodings"], []
    docs, sim, metal = e["docs"], e["ttsim"], e["tt-metal"] or []
    head = lambda op: {"name": "opcode", "low": 24, "width": 8, "fixed": op}  # noqa: E731
    names = lambda who, theirs, f: [(who, t["name"]) for t in theirs if t["low"] == f["low"]]  # noqa: E731
    same_sim, same_metal = (any(alike(theirs, d["fields"], w) for d in docs) for theirs, w in ((sim, False), (metal, True)))
    for d in docs:
        out.append((d["name"], "docs", [head(d["opcode"]), *(field(f, (same_sim and names("ttsim", sim, f) or []) + (same_metal and names("tt-metal", metal, f) or [])) for f in d["fields"])]))
    if sim and not same_sim:
        out.append((f"{name}.ttsim" if docs else name, "ttsim", [head(x["opcodes"][0]), *(field(f, names("tt-metal", metal, f) if alike(metal, sim, True) else []) for f in sim)]))
    if metal and not same_metal and not alike(metal, sim, True):
        out.append((f"{name}.tt-metal" if out else name, "metal", [head(x["opcodes"][0]), *map(field, sorted(metal, key=lambda f: -f["low"]))]))
    return out or [(name, "ttsim", [head(x["opcodes"][0])])]


def forms(name, x):
    has = {CHIP[c]: forms_on(name, x["chips"][c]) for c in CHIP if x["chips"][c]}
    out = []
    for id in dict.fromkeys(f[0] for fs in has.values() for f in fs):
        mine = {c: next((f for f in fs if f[0] == id), None) for c, fs in has.items()}
        mine = {c: f for c, f in mine.items() if f}
        split = len({json.dumps(f) for f in mine.values()}) > 1
        for on in ([[c] for c in mine] if split else [list(mine)]):
            _, by, fields = mine[on[0]]
            free = [f["name"] for f in fields if "fixed" not in f]
            absent = [c for c in has if c not in on]
            text = name if not free else f"{name}({', '.join(f + '=0' for f in free)})"
            out.append({"id": f"{id}.{on[0]}" if split else id, "text": text, "by": by, "fields": fields, **({"absent": absent} if absent else {})})
    return sorted(out, key=lambda f: ["docs", "ttsim", "metal"].index(f["by"]))


def rules(name, x):
    out = []
    for r in x["rules"]:
        if r["effect"] == "safe":
            continue
        after, before, need = (s.replace("*", name) for s in r["order"])
        out.append({"after": after, "before": before, "effect": EFFECT[r["effect"]], **({"need": need} if need else {}), "say": r["rule"], "by": "docs", "ref": r["source"], **({} if len(r["chips"]) == 2 else {"chips": [CHIP[c] for c in r["chips"]]})})
    return plain(out, ("after", "before"))


def state(x):
    rows = [{"name": s["name"], "how": s["how"], **({"implicit": True} if s["implicit"] else {})} for s in x["state"]]
    return rows + [{"name": s, "how": "read", "implicit": True} for s in x["settings"] if s != "Packers"]       # the packers are no setting


def notes(x, audit):
    per = {}
    for c, chip in CHIP.items():
        if x["chips"][c]:
            got = audit[c].get(x["chips"][c]["ttsim"]["as"], {})
            verdict, level = VERDICT[x["chips"][c]["ttsim"]["state"]]
            say = " ".join(up(n["text"]).rstrip(".") + "." + (f" ({n['url']})" if n.get("url") else f" (tensix.cpp, line {n['line']})" if n.get("line") else "") for n in got.get("notes", []))
            per[chip] = [{"id": "ttsim", "verdict": verdict, "level": level, **({"say": say} if say else {}), "by": "ttsim"}]
    return chipped(per)


def code(x):
    """How a program comes to have it: tt-metal's macro, then the compute API calls whose code contains it."""
    per = {}
    for c, chip in CHIP.items():
        if x["chips"][c]:
            m = x["chips"][c]["macros"]
            per[chip] = [{"say": f"TTI_{n}({', '.join(a)})", "needs": "ckernel_ops.h", "by": "metal"} for n, a in m.items()]
            per[chip] += [{"say": f"{k['call']}()" + ("" if k["through"] == k["call"] else f", in {k['through']}"), "by": "metal", "ref": f"{k['file']}:{k['line']}"} for k in x["chips"][c]["calls"]]
    # The same call sits in another file on each chip; one that both have is said once, with the first file.
    seen, out = {}, []
    for c, rows in per.items():
        for r in rows:
            seen.setdefault(r["say"], (r, []))[1].append(c)
    for r, on in seen.values():
        out.append(r if len(on) == len(per) else {**r, "chips": on})
    return sorted(out, key=lambda r: "needs" not in r)


def near(x):
    out = []
    for n in x["near"]:
        say = {"say": n["but"]} if n["but"] else {}
        if n["isa"] == "cpu":
            out += [{"set": s, "id": i, "close": "near", **say} for s, i in (t.split("/") for t in CPU[n["op"]].split())]
        elif re.match(r"[A-Z0-9]+\b", n["op"]):
            out.append({"set": "sass", "id": re.match(r"[A-Z0-9]+", n["op"])[0], "close": "near", **say})
    return out


def detail(name, x):
    parts = []
    if not x["does"]:
        parts.append("Tenstorrent's documentation doesn't describe it for these chips. Its bits are as ttsim and tt-metal have them.")
    for r in x["rules"]:
        if r["effect"] == "safe":
            parts.append(("" if len(r["chips"]) == 2 else f"On {CHIP[r['chips'][0]].capitalize()}: ") + r["rule"])
    said = {CHIP[c]: " ".join(x["chips"][c]["disagree"]) for c in CHIP if x["chips"][c]}
    for text in dict.fromkeys(filter(None, said.values())):
        on = [c.capitalize() for c in said if said[c] == text]
        parts.append(text if len(on) == len(said) else f"{on[0]}: {text}")
    count = {CHIP[c]: x["chips"][c]["call_count"] for c in CHIP if x["chips"][c] and x["chips"][c]["call_count"] > 6}
    if count:
        parts.append(f"Compute API calls that lead to it: {', '.join(f'{n} on {c.capitalize()}' for c, n in count.items())}.")
    return "\n\n".join(parts)


def instruction(name, x, audit):
    names = [m for c in CHIP if x["chips"][c] for m in x["chips"][c]["macros"]]
    also = {f"TTI_{m}": "The tt-metal macro that puts it in the code" for m in names} | {f"TT_{m}": "The tt-metal macro that builds it while running" for m in names}
    also |= {x["chips"][c]["ttsim"]["as"]: "its name in ttsim" for c in CHIP if x["chips"][c] and name != "RMWCIB"}
    also |= {m: "one byte of the four" if name == "RMWCIB" else "its name in tt-metal" for m in names}
    also.pop(name, None)
    # A macro takes its arguments in tt-metal's order. Where another form with as many fields comes first, the numbers would land in the wrong ones, so the macro isn't a name here.
    made = forms(name, x)
    free = lambda f: [y["low"] for y in f["fields"] if "fixed" not in y]  # noqa: E731
    for c in CHIP:
        args = [a["low"] for a in (x["chips"][c] or {"encodings": {"tt-metal": None}})["encodings"]["tt-metal"] or []]
        first = next((f for f in made if len(free(f)) == len(args) and CHIP[c] not in f.get("absent", [])), None)
        if args and (not first or free(first) != args):
            also = {k: v for k, v in also.items() if not k.startswith(("TTI_", "TT_"))}
    more = {"detail": detail(name, x), "also": [{"id": k, "say": up(v)} for k, v in also.items()], "unit": [x["unit"]] if x["unit"] else [], "absent": [CHIP[c] for c in CHIP if not x["chips"][c]],
            "state": state(x), "times": times(name, x), "rules": rules(name, x), "notes": notes(x, audit), "code": code(x), "near": near(x)}
    where = {"by": "docs", "ref": f"{BLOB}/TensixTile/TensixCoprocessor/{x['page']}.md"} if x["page"] else {"by": "ttsim"}
    return {"id": name, "say": x["does"] or "", "kind": KIND[name], "forms": made, **{k: v for k, v in more.items() if v}, **where}


def tensix(facts):
    audit, ins = ttcore.audit()["chips"], facts["instructions"]
    used = sorted({s["name"] for x in ins.values() for s in state(x)}, key=lambda s: (s not in STATES, s))
    settings = {s for x in ins.values() for s in x["settings"]}
    return {
        "format": 1, "id": "tt", "title": "Tensix", "aliases": ["tensix", "tenstorrent", "wormhole", "blackhole"], "about": "The instructions of Tenstorrent's Tensix coprocessor, which three RISC-V cores of each tile push to its units.",
        "chips": CHIPS, "encoding": {"bits": 32, "order": "little"},
        "sources": {"docs": {"title": "Tenstorrent's documentation", "url": facts["docs"]["repo"].removesuffix(".git"), "version": facts["docs"]["commit"][:7], "licence": "Apache-2.0, and CC BY-ND 4.0 for images; facts only, in our words"},
                    "ttsim": {"title": "ttsim", "url": facts["ttsim"]["repo"].removesuffix(".git"), "version": facts["ttsim"]["tag"], "licence": "Apache-2.0", "detail": "Tenstorrent's simulator. It gives results, not times"},
                    "metal": {"title": "tt-metal", "url": facts["tt_metal"]["repo"].removesuffix(".git"), "version": facts["tt_metal"]["tag"], "licence": "Apache-2.0"}},
        "units": [{"id": k, "about": v} for k, v in UNITS.items()],
        "states": [{"id": s, "about": STATES.get(s) or ("A setting" if s in settings else "")} if STATES.get(s) or s in settings else {"id": s} for s in used],
        "notes": {"ttsim": {"title": "In ttsim", "about": "How ttsim's result compares with the pseudocode in Tenstorrent's documentation, run side by side on random inputs. No chip was involved"}},
        "kinds": list(KINDS), "home": "/tt/",
        "try": [["SFPMAD", "One instruction on both chips"], ["dst reads", "What uses the Dst registers"], ["latency>4", "The slow ones, by the documentation"], ["unit:scalar", "What the Scalar Unit does"], ["84000000", "A word taken apart"]],
        "caveats": ["No time here was measured. They are the documentation's, and nobody has checked them on a chip.",
                    "The bits are those of the instruction itself. Inside RISC-V code the word is stored turned left by two bits, as .ttinsn.",
                    "A compute API call can lead to an instruction in some configurations only."],
        "instructions": [instruction(n, x, audit) for n, x in ins.items()]}


# ---------------------------------------------------------------- the RISC-V cores

def bits(name, low, width, **more):
    return {"name": name, "low": low, "width": width, **more}


RD, RS1, RS2 = bits("rd", 7, 5, say="where the result goes"), bits("rs1", 15, 5, say="first input"), bits("rs2", 20, 5, say="second input")
STEP = "in steps of 2 bytes"


def layout(kind, op, f3=0, f7=0):
    """The fields of one of the standard's layouts, in the order they are written in assembly."""
    o, f, s = bits("opcode", 0, 7, fixed=op), bits("funct3", 12, 3, fixed=f3), bits("funct7", 25, 7, fixed=f7)
    split = lambda *spans, **more: {"name": "offset", "bits": [b for hi, lo in spans for b in range(hi, lo - 1, -1)], "signed": True, **more}  # noqa: E731
    return {
        "R": [RD, RS1, RS2, s, f, o], "I": [RD, RS1, bits("imm", 20, 12, signed=True), f, o], "shift": [RD, RS1, bits("shamt", 20, 5, say="how far"), s, f, o],
        "one": [RD, RS1, bits("funct12", 20, 12, fixed=f7), f, o], "load": [RD, bits("offset", 20, 12, signed=True), {**RS1, "say": "address"}, f, o],
        "store": [{**RS2, "say": "value to store"}, split((31, 25), (11, 7)), {**RS1, "say": "address"}, f, o], "branch": [RS1, RS2, split((31, 31), (7, 7), (30, 25), (11, 8), say=STEP), f, o],
        "U": [RD, bits("imm", 12, 20, say="the upper 20 bits"), o], "J": [RD, split((31, 31), (19, 12), (20, 20), (30, 21), say=STEP), o],
        "csr": [RD, bits("csr", 20, 12, say="which control register"), RS1, f, o], "csri": [RD, bits("csr", 20, 12, say="which control register"), bits("uimm", 15, 5), f, o],
        "amo": [RD, {**RS2, "say": "value"}, {**RS1, "say": "address"}, bits("aqrl", 25, 2, say="acquire and release"), bits("funct5", 27, 5, fixed=f7), f, o],
        "fence": [bits("pred", 24, 4, say="which earlier accesses"), bits("succ", 20, 4, say="which later ones"), bits("fm", 28, 4, fixed=0), bits("rs1", 15, 5, fixed=0), f, bits("rd", 7, 5, fixed=0), o],
        "whole": [bits("funct12", 20, 12, fixed=f7), bits("rs1", 15, 5, fixed=0), f, bits("rd", 7, 5, fixed=0), o]}[kind]


# name: (layout, opcode, funct3, funct7 or what stands in its place, extension, kind, what it does)
A, L, C, M, S = "arithmetic", "logic and shifts", "control flow", "multiply and divide", "system"
RISCV = {
    "add": ("R", 0x33, 0, 0, "I", A, "Adds two registers."), "sub": ("R", 0x33, 0, 32, "I", A, "Subtracts the second register from the first."), "addi": ("I", 0x13, 0, 0, "I", A, "Adds a constant from -2048 to 2047."),
    "lui": ("U", 0x37, 0, 0, "I", A, "Puts a constant in the upper 20 bits and clears the rest."), "auipc": ("U", 0x17, 0, 0, "I", A, "Adds a constant in the upper 20 bits to the address of this instruction."),
    "slt": ("R", 0x33, 2, 0, "I", A, "1 if the first register is less than the second as signed numbers, else 0."), "sltu": ("R", 0x33, 3, 0, "I", A, "1 if the first register is less than the second as unsigned numbers, else 0."),
    "slti": ("I", 0x13, 2, 0, "I", A, "1 if the register is less than a constant as signed numbers, else 0."), "sltiu": ("I", 0x13, 3, 0, "I", A, "1 if the register is less than a sign-extended constant, both taken as unsigned, else 0."),
    "and": ("R", 0x33, 7, 0, "I", L, "Bitwise and."), "or": ("R", 0x33, 6, 0, "I", L, "Bitwise or."), "xor": ("R", 0x33, 4, 0, "I", L, "Bitwise exclusive or."),
    "andi": ("I", 0x13, 7, 0, "I", L, "Bitwise and with a constant."), "ori": ("I", 0x13, 6, 0, "I", L, "Bitwise or with a constant."), "xori": ("I", 0x13, 4, 0, "I", L, "Bitwise exclusive or with a constant."),
    "sll": ("R", 0x33, 1, 0, "I", L, "Shifts left by the low 5 bits of a register."), "srl": ("R", 0x33, 5, 0, "I", L, "Shifts right by the low 5 bits of a register and fills with zeros."), "sra": ("R", 0x33, 5, 32, "I", L, "Shifts right by the low 5 bits of a register and keeps the sign."),
    "slli": ("shift", 0x13, 1, 0, "I", L, "Shifts left by a constant."), "srli": ("shift", 0x13, 5, 0, "I", L, "Shifts right by a constant and fills with zeros."), "srai": ("shift", 0x13, 5, 32, "I", L, "Shifts right by a constant and keeps the sign."),
    "lb": ("load", 3, 0, 0, "I", "load", "Loads a byte and extends its sign."), "lh": ("load", 3, 1, 0, "I", "load", "Loads 16 bits and extends the sign."), "lw": ("load", 3, 2, 0, "I", "load", "Loads 32 bits."),
    "lbu": ("load", 3, 4, 0, "I", "load", "Loads a byte and fills with zeros."), "lhu": ("load", 3, 5, 0, "I", "load", "Loads 16 bits and fills with zeros."),
    "sb": ("store", 0x23, 0, 0, "I", "store", "Stores the low byte."), "sh": ("store", 0x23, 1, 0, "I", "store", "Stores the low 16 bits."), "sw": ("store", 0x23, 2, 0, "I", "store", "Stores 32 bits. To the instruction buffer, it pushes a Tensix instruction built while running."),
    "beq": ("branch", 0x63, 0, 0, "I", C, "Jumps if two registers are equal."), "bne": ("branch", 0x63, 1, 0, "I", C, "Jumps if two registers differ."), "blt": ("branch", 0x63, 4, 0, "I", C, "Jumps if the first register is less than the second, signed."),
    "bge": ("branch", 0x63, 5, 0, "I", C, "Jumps if the first register is at least the second, signed."), "bltu": ("branch", 0x63, 6, 0, "I", C, "Jumps if the first register is less than the second, unsigned."), "bgeu": ("branch", 0x63, 7, 0, "I", C, "Jumps if the first register is at least the second, unsigned."),
    "jal": ("J", 0x6F, 0, 0, "I", C, "Jumps, and keeps the address of the next instruction: a call."), "jalr": ("I", 0x67, 0, 0, "I", C, "Jumps to an address in a register plus a constant, and keeps the address of the next instruction."),
    "fence": ("fence", 0x0F, 0, 0, "I", S, "Orders memory accesses, in the standard. On Wormhole it does nothing, and on Blackhole it doesn't wait for stores to arrive."),
    "ecall": ("whole", 0x73, 0, 0, "I", S, "Stops the core for a debugger on Wormhole and does nothing on Blackhole."), "ebreak": ("whole", 0x73, 0, 1, "I", S, "Stops the core for a debugger."),
    "mul": ("R", 0x33, 0, 1, "M", M, "Multiplies and keeps the low 32 bits."), "mulh": ("R", 0x33, 1, 1, "M", M, "The high 32 bits of a signed product."), "mulhsu": ("R", 0x33, 2, 1, "M", M, "The high 32 bits of a signed number times an unsigned one."), "mulhu": ("R", 0x33, 3, 1, "M", M, "The high 32 bits of an unsigned product."),
    "div": ("R", 0x33, 4, 1, "M", M, "Divides signed numbers and rounds toward zero."), "divu": ("R", 0x33, 5, 1, "M", M, "Divides unsigned numbers."), "rem": ("R", 0x33, 6, 1, "M", M, "The remainder of a signed division."), "remu": ("R", 0x33, 7, 1, "M", M, "The remainder of an unsigned division."),
    "csrrw": ("csr", 0x73, 1, 0, "Zicsr", S, "Swaps a control register with a register."), "csrrs": ("csr", 0x73, 2, 0, "Zicsr", S, "Reads a control register and sets the bits that are 1 in a register."), "csrrc": ("csr", 0x73, 3, 0, "Zicsr", S, "Reads a control register and clears the bits that are 1 in a register."),
    "csrrwi": ("csri", 0x73, 5, 0, "Zicsr", S, "Reads a control register and writes a constant to it."), "csrrsi": ("csri", 0x73, 6, 0, "Zicsr", S, "Reads a control register and sets the bits that are 1 in a constant."), "csrrci": ("csri", 0x73, 7, 0, "Zicsr", S, "Reads a control register and clears the bits that are 1 in a constant."),
    **{f"amo{n}.w": ("amo", 0x2F, 2, f5, "Zaamo", "atomic", f"{does} in L1, atomically, and returns the old value.") for n, f5, does in (("swap", 1, "Writes 32 bits"), ("add", 0, "Adds to 32 bits"), ("xor", 4, "Bitwise exclusive or on 32 bits"), ("and", 12, "Bitwise and on 32 bits"),
        ("or", 8, "Bitwise or on 32 bits"), ("min", 16, "Keeps the smaller of two signed numbers"), ("max", 20, "Keeps the larger of two signed numbers"), ("minu", 24, "Keeps the smaller of two unsigned numbers"), ("maxu", 28, "Keeps the larger of two unsigned numbers"))},
    **{f"sh{n}add": ("R", 0x33, 2 * n, 16, "Zba", A, f"Shifts the first register left by {n} and adds the second: an address in an array of {2 ** n}-byte items.") for n in (1, 2, 3)},
    "andn": ("R", 0x33, 7, 32, "Zbb", L, "And with the second register's bits flipped."), "orn": ("R", 0x33, 6, 32, "Zbb", L, "Or with the second register's bits flipped."), "xnor": ("R", 0x33, 4, 32, "Zbb", L, "Exclusive or with the result's bits flipped."),
    "clz": ("one", 0x13, 1, 0x600, "Zbb", L, "Counts the zeros above the highest 1."), "ctz": ("one", 0x13, 1, 0x601, "Zbb", L, "Counts the zeros below the lowest 1."), "cpop": ("one", 0x13, 1, 0x602, "Zbb", L, "Counts the ones."),
    "sext.b": ("one", 0x13, 1, 0x604, "Zbb", L, "Extends the sign of a byte."), "sext.h": ("one", 0x13, 1, 0x605, "Zbb", L, "Extends the sign of 16 bits."), "zext.h": ("one", 0x33, 4, 0x080, "Zbb", L, "Keeps the low 16 bits."),
    "min": ("R", 0x33, 4, 5, "Zbb", A, "The smaller of two signed numbers."), "minu": ("R", 0x33, 5, 5, "Zbb", A, "The smaller of two unsigned numbers."), "max": ("R", 0x33, 6, 5, "Zbb", A, "The larger of two signed numbers."), "maxu": ("R", 0x33, 7, 5, "Zbb", A, "The larger of two unsigned numbers."),
    "rol": ("R", 0x33, 1, 48, "Zbb", L, "Rotates left by a register."), "ror": ("R", 0x33, 5, 48, "Zbb", L, "Rotates right by a register."), "rori": ("shift", 0x13, 5, 48, "Zbb", L, "Rotates right by a constant."),
    "rev8": ("one", 0x13, 5, 0x698, "Zbb", L, "Reverses the order of the bytes."), "orc.b": ("one", 0x13, 5, 0x287, "Zbb", L, "Makes each byte all ones, unless it is zero."),
}
# What the assembler takes and a listing shows, though it is one of the above or two of them.
SHORT = {
    "addi": {"li": "a constant from -2048 to 2047; a larger one starts with lui", "mv": "copies a register", "nop": "does nothing"}, "auipc": {"la": "an address, with an addi after it", "lla": "an address, with an addi after it"},
    "jal": {"j": "jumps and keeps no address"}, "jalr": {"jr": "jumps to a register", "ret": "returns", "call": "calls, with an auipc before it", "tail": "jumps to a function, with an auipc before it"},
    "xori": {"not": "flips every bit"}, "sub": {"neg": "negates"}, "sltiu": {"seqz": "1 if the register is zero"}, "sltu": {"snez": "1 if the register isn't zero"}, "slt": {"sltz": "1 if below zero", "sgtz": "1 if above zero", "sgt": "greater, with the inputs exchanged"},
    "beq": {"beqz": "jumps if zero"}, "bne": {"bnez": "jumps if not zero"}, "bge": {"blez": "jumps if zero or below", "bgez": "jumps if zero or above", "ble": "jumps if less or equal, with the inputs exchanged"},
    "blt": {"bltz": "jumps if below zero", "bgtz": "jumps if above zero", "bgt": "jumps if greater, with the inputs exchanged"}, "bltu": {"bgtu": "jumps if greater, unsigned, with the inputs exchanged"}, "bgeu": {"bleu": "jumps if less or equal, unsigned, with the inputs exchanged"},
    "andi": {"zext.b": "keeps the low byte"}, "csrrs": {"csrr": "reads a control register"}, "csrrw": {"csrw": "writes a control register"},
}


def riscv_times(name, kind):
    t = lambda what, value, **more: entry(what, value, ref=riscv.README, **more)  # noqa: E731
    both = {"chips": ["blackhole"]}, {"chips": ["wormhole"]}
    if name.startswith("mul"):
        return [t("latency", 2, **both[0]), t("every", 1, **both[0]), t("latency", 2, **both[1]), t("every", 2, **both[1])]
    if kind == M:
        return [t(w, v, high=h, when=c) for c, v, h in (("dividing by 0 or 1", 2, None), ("other numbers", 6, 33)) for w in ("latency", "every")]
    if kind == C:
        return [t("every", 1), t("mispredicted", 4, **both[0]), t("mispredicted", 2, **both[1])]
    if kind == "load":
        out = [t("latency", 2, bound="least", why="It depends on where it reads"), t("every", 1, when="the wait is under 5 cycles", **both[1])]
        for where, wh, bh in riscv.LOADS:
            if "atomic" in where:
                continue
            if wh == bh:
                v, _, b = number(wh)
                out.append(t("latency", v, bound=b, when=f"from {where}"))
            else:
                out += [t("latency", 2, when=f"from {where}, in the small data cache", **both[0]), t("latency", 8, bound="least", when=f"from {where}")]
        return out
    if kind == "atomic":
        return [t("latency", 12, bound="least")]
    if kind == "store":
        return [t("every", 5, bound="least", when="to L1", why="On Blackhole, small ones that fill a 16-byte block together count as one"), t("every", 1, when="to anywhere else")]
    return [] if kind == S else [t("latency", 1), t("every", 1)]


def example(name, kind):
    return name + {"R": " a0, a1, a2", "I": " a0, a1, 4", "shift": " a0, a1, 4", "one": " a0, a1", "load": " a0, 4(a1)", "store": " a0, 4(a1)", "branch": " a0, a1, 8", "U": " a0, 4", "J": " ra, 8", "csr": " a0, 0x300, a1", "csri": " a0, 0x300, 4", "amo": " a0, a2, (a1)", "fence": " rw, rw", "whole": ""}[kind]


VALUES = {"R": (10, 11, 12), "I": (10, 11, 4), "shift": (10, 11, 4), "one": (10, 11), "load": (10, 4, 11), "store": (10, 4, 11), "branch": (10, 11, 4), "U": (10, 4), "J": (1, 4), "csr": (10, 0x300, 11), "csri": (10, 0x300, 4), "amo": (10, 12, 11, 0), "fence": (3, 3), "whole": ()}


def packed(fields, values):
    """The bytes in memory order of a word with these values in its free fields, in their order."""
    word, values = 0, iter(values)
    for f in fields:
        v = f["fixed"] if "fixed" in f else next(values)
        at = f.get("bits") or range(f["low"] + f["width"] - 1, f["low"] - 1, -1)
        word |= sum((v >> i & 1) << b for i, b in enumerate(reversed(at)))
    return word.to_bytes(4, "little").hex()


def riscv_instruction(name):
    kind, op, f3, f7, ext, group, say = RISCV[name]
    fields = layout(kind, op, f3, f7)
    form = {"id": name, "text": example(name, kind), "code": packed(fields, VALUES[kind]), "fields": fields, **({"needs": [ext]} if ext != "I" else {})}
    acts = {"load": ["load"], "store": ["store"], "atomic": ["load", "store"], C: ["branch"]}.get(group) or (["barrier"] if name == "fence" else [])
    state_ = [{"name": "memory", "how": {"load": "read", "store": "write", "atomic": "both"}[group]}] if group in ("load", "store", "atomic") else [{"name": "pc", "how": "write", "implicit": True}] if group == C else [{"name": "pc", "how": "read", "implicit": True}] if name == "auipc" else [{"name": "control registers", "how": "both"}] if name.startswith("csr") else []
    more = {"also": [{"id": k, "say": up(v)} for k, v in SHORT.get(name, {}).items()], "absent": ["wormhole"] if ext not in "IM" else [], "state": state_, "times": riscv_times(name, group)}
    if group == "load":
        more["rules"] = [{"after": name, "before": "an instruction that uses the value", "effect": "stalls", "say": "The core waits for the value by itself. Put unrelated instructions between them to hide the wait.", "by": "docs", "ref": riscv.README}]
    return {"id": name, "say": say, "kind": group, "forms": [{**form, **({"acts": acts} if acts else {})}], **{k: v for k, v in more.items() if v}, "by": "docs", "ref": f"{BLOB}/TensixTile/{riscv.README if ext == 'M' else riscv.SET}.md"}


def cores():
    return {
        "format": 1, "id": "tt-riscv", "title": "Tensix RISC-V", "aliases": ["riscv", "rv32", "rv32im", "baby-riscv"], "about": "The integer instructions of the five small RISC-V cores in a Tensix tile, which move data and push the Tensix instructions.",
        "chips": [{**c, "detail": riscv.MARCH[k]} for c, k in zip(CHIPS, CHIP)], "encoding": {"bits": 32, "order": "little"},
        "sources": {"docs": {"title": "Tenstorrent's documentation", "url": ttcore.DOCS["repo"].removesuffix(".git"), "version": ttcore.DOCS["commit"][:7], "licence": "Apache-2.0, and CC BY-ND 4.0 for images; facts only, in our words", "detail": "The bits are the RISC-V standard's, checked against LLVM's assembler"}},
        "states": [{"id": "memory"}, {"id": "pc", "about": "The address of the instruction"}, {"id": "control registers", "about": "Blackhole only"}],
        "times": {"mispredicted": {"title": "Lost when predicted wrongly", "about": "Cycles lost when a jump goes the way the core didn't expect"}},
        "kinds": [A, L, M, "load", "store", "atomic", C, S], "home": "/tt/", "try": [["lw", "How long a load takes, by where it reads"], ["kind:divide", "The slow arithmetic"], ["mv", "A short form, and what it really is"]],
        "caveats": ["No time here was measured. They are the documentation's, and nobody has checked them on a chip.",
                    "Blackhole's floating point, half precision and vector instructions aren't here yet, nor are pack, brev8 and grevi. " + "The Tenstorrent explorer builds for rv32im, which doesn't use them.",
                    "A Tensix instruction in the code of a core is a word of its own, .ttinsn. It is in the Tensix set."],
        "instructions": [riscv_instruction(n) for n in RISCV]}


# ---------------------------------------------------------------- links from a listing, and the files

def write(facts):
    for name, doc in (("tensix", tensix(facts)), ("riscv", cores())):
        line = lambda v: json.dumps(v, ensure_ascii=False)  # noqa: E731
        top = "".join(f"{line(k)}: {line(v)},\n" for k, v in doc.items() if k != "instructions")
        rows = ",\n".join(line(x) for x in doc["instructions"])            # one line for each, so a change is easy to see
        (HERE / f"{name}.isa.json").write_text(f'{{{top}"instructions": [\n{rows}\n]}}\n')
        print(f"{name}.isa.json: {len(doc['instructions'])} instructions, {sum(len(x['forms']) for x in doc['instructions'])} forms")


if __name__ == "__main__":
    write(json.loads((HERE / "facts.json").read_text()))
