"""One kernel over many chips at once: what the compiler made for each, what llvm-mca's table says of it, and whether it gives the right answer.

    python3 explorer.py across saxpy.c                    every chip in cpu/processors, built and modelled
    python3 explorer.py across saxpy.c --run              and run in Rosetta 2, Bochs or QEMU, and compared with this Mac's own result
    python3 explorer.py across saxpy.c --chip zen5 --chip granite-rapids --json
    python3 explorer.py across --list                     the chips, whose timing table LLVM uses for each, and where its code runs here

Cycles here are modelled, never measured, and each row says from which chip's table. A row's number is for the main loop alone.
"""
from __future__ import annotations

import concurrent.futures
import json
import re
from pathlib import Path

import anyfn
import catalog
import core
import deep

WIDTHS = {"v512": 512, "v256": 256, "v128": 128}
LETTERS = {"arm64": 128, "riscv64": 64}             # what LLVM's vscale counts in, in bits


def vector_of(built, goal):
    """The vectors the main loop works with: {bits, text}. A register length for SVE and RISC-V comes from the chip, since the code doesn't say it."""
    if not built["loops"]:
        return {"bits": 0, "text": "no loop"}
    loop = built["loops"][0]
    rows = [r for r in built["rows"][loop["start"]:loop["end"] + 1] if "text" in r]
    kinds = {r["vec"] for r in rows if r["vec"]}
    if "rvv" in kinds:
        group = next((m[1] for r in rows + built["rows"][:loop["start"]][::-1] for m in [re.match(r"vseti?vli?\t.*\be\d+, *(mf?\d)", r.get("text", ""))] if m), "m1")
        return {"bits": goal["bits"], "text": f"RVV, {goal['bits']}" + ("" if group == "m1" else f" in groups of {group[1:]}" if group[1] != "f" else f", 1/{group[2:]} used")}
    if "sve" in kinds and not any("\tq" in r["text"] or re.search(r"\bv\d+", r["text"]) for r in rows):
        return {"bits": goal["bits"], "text": f"SVE, {goal['bits']}"}
    best = max((WIDTHS.get(k, 128) for k in kinds), default=0)
    return {"bits": best, "text": str(best) if best else "none, one at a time"}


def elements_of(built, goal):
    """How many trips of the source's loop one pass of the main loop does, from what the compiler said when it vectorized or unrolled it, or None."""
    if not anyfn.own_loops(built):
        return None
    loop = anyfn.own_loops(built)[0]
    said = [r["text"] for r in built["remarks"] if r["state"] == "done" and r["line"] in loop["lines"]]
    got = {tuple(map(int, m.groups(default="0")[1:])) + (bool(m[1]),) for t in said for m in [re.search(r"vectorized loop \(vectorization width: (vscale x )?(\d+), interleaved count: (\d+)\)", t)] if m}
    if loop["vector"]:
        if len(got) != 1:
            return None
        width, copies, scaled = got.pop()
        return width * copies * (goal["bits"] // LETTERS[goal["arch"]] if scaled else 1)
    if got:                                             # the vector loop is somewhere else: this one is not the main one after all
        return None
    unrolled = {int(m[1]) for t in said for m in [re.search(r"unrolled loop by a factor of (\d+)", t)] if m}
    return unrolled.pop() if len(unrolled) == 1 else None if unrolled else 1


def agrees(per_element, loop, elements, nested):
    """Whether the count of instructions that ran fits the elements the compiler's remark led to. None when there is nothing to tell by."""
    if nested or not elements or per_element is None:
        return None
    return 0.97 <= per_element / (loop["instructions"] / elements) <= 1.6


def one(source, ident, flags="-O3", lang="c", function=None):
    """One chip's row, built and modelled. Nothing runs."""
    goal = core.TARGETS[ident]
    row = {"id": ident, "name": goal["label"], "maker": goal["maker"], "arch": goal["arch"], "vector_unit": goal["vector"],
           "note": goal["note"], "timing": {"kind": "modelled", "table": goal["table"], "own": goal["own"], "warn": goal["warn"], "doubt": goal.get("doubt", "")}, "places": goal["places"]}
    try:
        built = core.compile_kernel(source, "clang", ident, flags, lang, function=function)
    except core.Refused as err:
        return {**row, "error": str(err)}
    if not built["ok"]:
        first = next(x for x in built["problems"] if x["level"] == "error")
        return {**row, "error": f"line {first['line']}: {first['text']}"}
    row.update(command=built["command"], instructions=sum("text" in r for r in built["rows"]), vector=vector_of(built, goal), elements=elements_of(built, goal), loop=None, several=built["plan"].get("several", False))
    if not anyfn.own_loops(built):
        return {**row, "timing": {**row["timing"], "why": "This build has no loop to model."}}
    loop = anyfn.own_loops(built)[0]
    row["loop"] = {k: loop[k] for k in ("start", "end", "instructions", "vector", "lines", "function")}
    row["nested"] = any(x is not loop and x["function"] == loop["function"] and x["start"] <= loop["start"] and x["end"] >= loop["end"] for x in built["loops"])
    try:
        m = core.model(built["rows"], loop["start"], loop["end"], built["arch"], goal["cpu"])
        row["timing"].update(cycles=m["cycles"], limit=m["limit"], per_element=m["cycles"] / row["elements"] if row["elements"] else None)
    except core.Refused as err:
        row["timing"]["why"] = str(err)
    return row


def tried(source, ident, flags="-O3", lang="c", n=None, function=None):
    """One chip's build run where it can be: {kind, label, ok, native, instructions…}, without the results themselves."""
    import emulate
    goal = core.TARGETS[ident]
    if not goal["runs"]:
        return {"kind": None, "why": goal["why"]}
    try:
        place = emulate.choose(source, core.plan(source, lang, function, ident), "clang", ident, flags, lang)
        got = emulate.translated(source, ident, flags, lang, n, function=function) if place == "rosetta" else emulate.run(source, ident, "clang", flags, lang, n, place, function)
    except core.Refused as err:
        return {"kind": None, "why": str(err)}
    got.pop("output", None)
    return {**got, "ok": got["native"]["ok"]}


def pick(names):
    """The chips a wish means: ids, makers or architectures; all of them when there is none."""
    if not names:
        return list(catalog.CHIPS)
    out = []
    for w in names:
        fits = [k for k, c in catalog.CHIPS.items() if w.lower() in (k, c.get("same_as"), c["cpu"], c["maker"].lower(), c["arch"], core.NAMES[c["arch"]].lower())]
        if not fits:
            raise core.Refused(f"There is no chip {w}. There is {', '.join(catalog.CHIPS)}.")
        out += [k for k in fits if k not in out]
    return out


def table(source, names=None, flags="-O3", lang="c", n=None, run=False, tell=lambda row: None, function=None):
    """The whole comparison. `tell` hears each row as it is done."""
    p = core.plan(source, lang, function)
    tools = core.tools()
    if tools["compilers"].get("clang", {}).get("path") != str(core.LLVM / "clang"):
        raise core.Refused("Comparing chips needs Homebrew's LLVM, for its compilers and tables: brew install llvm.")
    rows = []
    with concurrent.futures.ThreadPoolExecutor(2) as pool:
        for row in pool.map(lambda k: one(source, k, flags, lang, function), pick(names)):
            if run and "error" not in row:
                row["run"] = tried(source, row["id"], flags, lang, n, function)
                if row.get("loop"):
                    row["counted"] = agrees(None if row["several"] else row["run"].get("instructions_per_element"), row["loop"], row["elements"], row["nested"])
            rows.append(row)
            tell(row)
    return {"kind": "modelled", "llvm": tools["compilers"]["clang"]["version"], "stale": catalog.older(tools["compilers"]["clang"]["version"]), "flags": flags, "function": p.get("function", "kernel"), "says": p.get("says", ""), "rows": rows}


# ---------------------------------------------------------------- the command

def add(sub):
    a = sub.add_parser("across", help="one kernel over many chips: modelled cycles, vectors, whose timing table, and whether the result is right")
    a.add_argument("file", nargs="?", metavar="FILE[:FUNCTION]", help="kernel or the only function, unless you name another")
    a.add_argument("--chip", action="append", metavar="NAME", help="a chip, a maker or arm, x86, risc-v; as many as you like. All of them unless you say")
    a.add_argument("--flags", default="-O3")
    a.add_argument("--run", action="store_true", help="also run each build in Rosetta 2, Bochs or QEMU, and compare its result with this Mac's (a second or two each)")
    a.add_argument("-n", type=int)
    a.add_argument("--list", action="store_true", help="the chips and where each number would come from")
    a.add_argument("--json", action="store_true")


def answer(r):
    if not r:
        return ""
    if not r["kind"]:
        return f"not run: {r['why']}"
    c = r["native"]
    return f"{'right' if r['ok'] else 'WRONG'}, " + ("same bits" if c["same"] else f"off by {c['max']:.1e} at most" if c["max"] is not None else "not finite") + f" ({r['label']})"


def main(args):
    if args.list:
        rows = [{"id": k, **{x: core.TARGETS[k][x] for x in ("label", "maker", "arch", "vector", "bits", "sold_as", "flags", "table", "own", "warn", "places")}} for k in pick(args.chip)]
        if args.json:
            print(json.dumps(rows, indent=1))
            return 0
        print(f"{'chip':<21}{'name':<32}{'vectors':<18}{'LLVM ' + catalog.MADE['llvm'] + ' times it with':<46}runs here in")
        for r in rows:
            print(f"{r['id']:<21}{r['label']:<32}{r['vector'] + (' ' + str(r['bits']) if r['bits'] else ''):<18}{(r['table'] or 'nothing: no table') + ('' if r['own'] or not r['table'] else ', borrowed'):<46}{' or '.join(r['places']) or 'nothing installed'}")
        return 0
    if not args.file:
        raise core.Refused("Name a C or C++ file, or use --list.")
    if args.file.endswith(".py"):
        raise core.Refused("Python has no machine code of its own to compare. Name a C or C++ file.")
    args.file, function = deep.parts(args.file)
    lang = deep.language(args.file)

    def tell(r):
        if args.json:
            return
        if "error" in r:
            print(f"{r['name']:<32}didn't build: {r['error']}", flush=True)
            return
        t = r["timing"]
        each = f"{t['per_element']:.3f}" if t.get("per_element") else f"({t['cycles']:g} a pass)" if t.get("cycles") else "–"
        whose = t["table"] or "no table"
        print(f"{r['name']:<32}{each:>14}  {(r['vector']['text'])[:24]:<25}{(r['loop'] or {}).get('instructions', '–'):>6} / {r['elements'] or '?':<6}{whose + (' (doubtful)' if t['doubt'] else '' if t['own'] or not t['table'] else ' (borrowed)'):<44}{answer(r.get('run'))}".rstrip(), flush=True)
        if r.get("counted") is False:
            print(f"{'':<32}the count of what ran doesn't fit {r['elements']} elements a pass, so don't trust the cycles an element")
    if not args.json:
        print(f"{'':<32}{'cycles an':>14}  {'bits a vector':<25}{'loop: instr. / elements':<17}{'  timing table'}\n{'':<32}{'element*':>14}")
    got = table(Path(args.file).read_text(), args.chip, args.flags, lang, args.n, args.run, tell, function)
    if args.json:
        print(json.dumps(got, indent=1))
    else:
        print("* Modelled by llvm-mca for the main loop, with all data in the first cache. Nothing here was timed." + (" Results are compared with this Mac's own; an emulator shows that code is right, not how fast a chip is." if args.run else ""))
        if got["says"]:
            print(got["says"])
        for doubt in dict.fromkeys(f"{r['timing']['table']}: {r['timing']['doubt']}" for r in got["rows"] if r["timing"]["doubt"]):
            print(doubt)
        for note in dict.fromkeys(r["note"] for r in got["rows"] if r["note"]):
            print("Rows that end in 512-bit: " + note)
        if got["stale"]:
            print(got["stale"])
    return 1 if any("error" in r or r.get("run", {}).get("ok") is False for r in got["rows"]) else 0


# ---------------------------------------------------------------- the page's calls (server.py adds them to its own)

def _asked(body):
    source, lang, flags = body.get("source"), body.get("lang", "c"), body.get("flags", "-O3")
    if not isinstance(source, str) or not isinstance(flags, str) or lang not in ("c", "c++"):
        raise core.Refused("Comparing chips takes C or C++ source and flags.")
    function = body.get("function") or None
    if function is not None and not isinstance(function, str):
        raise core.Refused("The function must be a name.")
    return source, flags, lang, function


def api_across(body):
    """Every chip built and modelled, with nothing run: a second or two."""
    source, flags, lang, function = _asked(body)
    return table(source, None, flags, lang, function=function)


def api_tried(body):
    """One chip's build run. The page asks for one at a time, so that it can show each as it comes."""
    source, flags, lang, function = _asked(body)
    if body.get("chip") not in catalog.CHIPS:
        raise core.Refused("There is no such chip.")
    got = tried(source, body["chip"], flags, lang, function=function)
    row = one(source, body["chip"], flags, lang, function) if got.get("instructions_per_element") else {}
    return {**got, "counted": agrees(None if row["several"] else got["instructions_per_element"], row["loop"], row["elements"], row["nested"]) if row.get("loop") else None}


API = {"across": api_across, "tried": api_tried}
