"""The embedded explorer's engine: build a kernel for a Raspberry Pi or a microcontroller, map its assembly to the source, say how long
its loops should take, and hold its size against what the chip has.

A board is one file in boards/ (ADDING_A_BOARD.md); nothing here names one. Every number says where it came from (`kind`):
  modelled    llvm-mca's estimate from LLVM's table for a core, or sums over documented numbers; nothing ran
  documented  cycles added up from the maker's own manual, for cores LLVM has no table for
  simulated   what ran in QEMU (emrun.py): right results and instruction counts, never a time
Standard library only. Needs Homebrew's LLVM, since Apple's Clang can't build for these chips.
"""
from __future__ import annotations

import functools
import json
import re
import shutil
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE.parent / "cpu") not in sys.path:
    sys.path.append(str(HERE.parent / "cpu"))
if str(HERE.parent / "calls") not in sys.path:
    sys.path.append(str(HERE.parent / "calls"))
import callplan  # noqa: E402
import core  # noqa: E402

Refused = core.Refused
INCLUDE = HERE / "runtime/include"
KINDS = ("measured", "documented", "modelled", "unknown")
NEEDS = {"id": str, "name": str, "maker": str, "kind": str, "page": str, "units": list, "facts": list, "curves": list, "core": str, "fpu": str, "simd": bool,
         "build": dict, "timing": dict, "code": dict, "recording": dict}
COMMENT = {"arm64": "//", "thumb": "@", "riscv32": "#"}
_CC = "eq|ne|cs|hs|cc|lo|mi|pl|vs|vc|hi|ls|ge|lt|gt|le"
BRANCH = {"arm64": re.compile(rf"b(\.?({_CC}))?|cbn?z|tbn?z"), "thumb": re.compile(rf"b({_CC})?(\.[nw])?|cbn?z|le"), "riscv32": re.compile(r"b(eq|ne|lt|ge|gt|le)u?z?|j|c\.j|c\.bn?eqz")}
CALL = {"arm64": re.compile(r"blr?"), "thumb": re.compile(r"blx?"), "riscv32": re.compile(r"call|jal|jalr|tail")}


# ---------------------------------------------------------------- the boards

def problems(b) -> list[str]:
    """What is wrong with a board file, in words. The facts follow the shared format for chips."""
    bad = [f"{k} is missing or has the wrong type" for k, t in NEEDS.items() if not isinstance(b.get(k), t)]
    if "emulator" not in b:
        bad.append("emulator is missing: null says that there is none")
    if bad:
        return bad
    ids = {x["id"] for x in b["units"]}
    bad += [f"units: {x['id']} has a parent {x['parent']} that isn't there" for x in b["units"] if x["parent"] and x["parent"] not in ids]
    bad += [f"units: {x['id']} doesn't say what it is" for x in b["units"] if not x.get("about")]
    seen = set()
    for x in b["facts"]:
        w = f"facts: {x.get('unit')} {x.get('name')}"
        if x.get("unit") not in ids:
            bad.append(f"{w}: there is no such unit")
        if x.get("kind") not in KINDS or not x.get("source"):
            bad.append(f"{w}: needs a kind and a source")
        if (x.get("value") is None) != (x.get("kind") == "unknown") or x.get("kind") == "unknown" and not x.get("note"):
            bad.append(f"{w}: a value that isn't known is null, has the kind unknown and says why")
        seen.add((x.get("unit"), x.get("name")))
    if not any(u == "core" and n == "clock" for u, n in seen):
        bad.append("facts: core clock is missing")
    if b["build"].get("arch") not in COMMENT:
        bad.append(f"build.arch must be one of {', '.join(COMMENT)}")
    if not (HERE / "cores" / f"{b['core']}.json").is_file():
        bad.append("core must name a file in cores/")
    if b["timing"].get("by") not in ("llvm-mca", "documented"):
        bad.append("timing.by must be llvm-mca or documented")
    if b["timing"].get("by") == "documented" and not (HERE / "timing" / f"{b['timing'].get('table')}.json").is_file():
        bad.append("timing.table must name a file in timing/")
    return bad


_loaded = {}


def boards() -> dict:
    """Every board, by id. A file with a mistake in it is left out here and named by `python3 embedded/cli.py check`."""
    stamp = tuple((f, f.stat().st_mtime_ns) for f in sorted((HERE / "boards").glob("*.json")))
    if _loaded.get("stamp") != stamp:
        got = {}
        for f, _ in stamp:
            try:
                b = json.loads(f.read_text(encoding="utf-8"))
            except ValueError:
                continue
            if isinstance(b, dict) and b.get("id") == f.stem and not problems(b):
                got[f.stem] = b
        _loaded.update(stamp=stamp, boards=got)
    return _loaded["boards"]


def board(ident):
    got = boards().get(ident)
    if not got:
        raise Refused(f"There is no board {ident}. There is {', '.join(boards())}.")
    return got


def inside(b):
    """The board's memory levels and the parts of its core, in the shared formats (cache/FORMAT.md, core/FORMAT.md): cores/CORE.json, then what the board's own file says, field by field."""
    core_ = json.loads((HERE / "cores" / f"{b['core']}.json").read_text(encoding="utf-8"))
    memory = {x["id"]: dict(x) for x in core_["memory"]}
    for x in b.get("memory", ()):
        memory.setdefault(x["id"], {}).update(x)
    out = {"cores": core_["cores"], "memory": list(memory.values()), "pipeline": core_["pipeline"], "work": core_["work"], "notes": core_["notes"] + b.get("notes", [])}
    return dict(out, start=b["start"]) if b.get("start") else out


def fact(b, unit, name):
    """A fact about a board, or None. Look at its value: a fact can say that nobody knows."""
    return next((x for x in b["facts"] if (x["unit"], x["name"]) == (unit, name)), None)


def value(b, unit, name):
    return (fact(b, unit, name) or {}).get("value")


# ---------------------------------------------------------------- tools

def tool(name):
    path = core.LLVM / name
    if not path.exists():
        raise Refused(f"This needs {name} from Homebrew's LLVM: brew install llvm. Apple's Clang can't build for these chips.")
    return str(path)


@functools.lru_cache(None)
def linker():
    """How to call a linker that writes ELF, or None. Only running needs one."""
    for path in (core.LLVM / "ld.lld", *Path("/opt/homebrew/opt").glob("lld*/bin/ld.lld"), shutil.which("ld.lld")):
        if path and Path(path).exists():
            return [str(path)]
    homes = [Path.home() / ".rustup/toolchains", Path("/opt/homebrew/opt/rust"), Path("/usr/local")]
    for home in homes:
        found = sorted(home.glob("*/lib/rustlib/*/bin/rust-lld" if home.name == "toolchains" else "lib/rustlib/*/bin/rust-lld"), key=lambda p: "stable" not in str(p))
        if found:
            return [str(found[0]), "-flavor", "gnu"]
    return None


def command(b, lang, flags):
    """The compiler and what every build for this board has. Definitions of the C library come from runtime/include."""
    build = b["build"]
    cmd = [tool("clang"), "--target=" + build["triple"], *build["flags"], "-isystem", str(INCLUDE)]
    if build["arch"] == "riscv32":
        cmd += ["-mno-relax"]
    if lang == "c++":
        cmd += ["-x", "c++", "-nostdinc++", "-Drestrict=__restrict", "-fno-rtti"]     # Homebrew's C++ library is built for a Mac
    return [*cmd, *core.check_flags(flags), "-fno-exceptions", "-fno-asynchronous-unwind-tables", "-ffunction-sections"]


def shown(b, flags):
    return " ".join(["clang", "--target=" + b["build"]["triple"], *b["build"]["flags"], *flags.split()])


# ---------------------------------------------------------------- build

def compile_kernel(source, board_id, flags=None, lang="c", function=None):
    """One build: the listing by source line, its loops, sizes, stack, where it runs from, and what went wrong."""
    b = board(board_id)
    flags = b["build"]["opt"] if flags is None else flags
    head = {"board": board_id, "command": shown(b, flags), "arch": b["build"]["arch"]}
    try:
        p = plan(source, b, flags, lang, function)
    except callplan.Broken as err:
        return dict(head, ok=False, plan=None, function=function, problems=err.problems, remarks=[])
    file = "kernel.cpp" if lang == "c++" else "kernel.c"
    with tempfile.TemporaryDirectory(prefix="emb-") as tmp:
        Path(tmp, file).write_text(p["source"], encoding="utf-8")
        cmd = command(b, lang, flags)
        remarks = ["-Rpass=loop-vectorize|slp-vectorizer|loop-unroll", "-Rpass-missed=loop-vectorize", "-Rpass-analysis=loop-vectorize"] if b["simd"] else []
        code, _, err = core._call([*cmd, *remarks, "-g1", "-fdebug-info-for-profiling", "-fstack-usage", "-S", file, "-o", "kernel.s"], tmp, 30)
        if code is None:
            raise Refused("The compiler took over 30 seconds, so it was stopped.")
        out = {**head, "ok": code == 0, "plan": callplan.public(p), "function": p["function"], "problems": core._problems(err),
               "remarks": core._remarks(err, "clang") if code == 0 else []}
        if code != 0:
            if not out["problems"]:
                out["problems"] = [{"line": 1, "col": 1, "level": "error", "text": reason(err)}]
            return out
        out.update(parse(Path(tmp, "kernel.s").read_text(), out["arch"], p["function"], p["symbol"]))
        code, _, err = core._call([cmd[0], cmd[1], *b["build"]["flags"], *(["-mno-relax"] if out["arch"] == "riscv32" else []), "-c", "kernel.s", "-o", "kernel.o"], tmp, 30)
        if code != 0:
            raise Refused("The assembler refused the compiler's own output: " + (err.strip().splitlines() or ["no reason given"])[0][:300])
        main = next((f for f in out["functions"] if f["name"] == out["function"]), None)
        if main and not out["loops"]:                                    # nothing goes round, so the function as a whole is what there is to time
            body = [r for r in out["rows"][main["start"]:main["end"]] if "text" in r]
            out["loops"] = [{"start": main["start"], "end": main["end"] - 1, "label": None, "function": main["name"], "inner": True, "whole": True, "instructions": len(body), "vector": sum(1 for r in body if r["vec"]),
                             "elements": None, "lines": sorted({r["line"] for r in body if r["line"]})}]
        addresses(b, out, tmp)
        out["memory"] = memory(b, out, tmp)
    out["notes"] = mark(b, out)
    out["flash"] = flash(b, out)
    return out


def plan(source, b, flags, lang="c", function=None):
    """How to call one function on this board, and what to give it (calls/callplan.py). A made-up size fits every board here, so that they can be compared."""
    fixed = [x for x in flags.split() if not x.startswith("-O")]
    return callplan.plan(source, {"command": command(b, lang, " ".join(fixed)), "key": (b["build"]["triple"], *b["build"]["flags"], *fixed), "small": 32 << 10}, lang, function)


def reason(err):
    """The first error in a tool's output, for one that isn't at a line of the kernel."""
    lines = err.strip().splitlines() or ["The build failed."]
    return next((x.split("error: ", 1)[1] for x in lines if "error: " in x), lines[-1])[:300]


def parse(text, arch, main="kernel", symbol=None):
    """Rows of the listing by function, each with its source line, and the loops. Reads what Clang writes for ELF."""
    rows, functions, files, line, fn, section, copies = [], [], {}, None, None, ".text", 1
    known = set(re.findall(r"^\s*\.type\s+([\w.$]+),\s*[%@]function", text, re.M))
    comment = re.compile(r"(^|\s+)" + re.escape(COMMENT[arch]) + r"(\s.*)?$")
    for raw in text.splitlines():
        if arch == "thumb" and "@" in raw or COMMENT[arch] in raw:
            raw = comment.sub("", raw)
        bare = raw.strip()
        if not bare:
            continue
        m = re.match(r'\.file\s+(\d+)\s+(?:"[^"]*"\s+)?"([^"]*)"', bare)
        if m:
            files[m.group(1)] = m.group(2)
            continue
        m = re.match(r"\.loc\s+(\d+)\s+(\d+)", bare)
        if m:
            mine = re.search(r"(^|/)kernel\.\w+$", files.get(m.group(1), "kernel.c"))
            line = int(m.group(2)) if mine and m.group(2) != "0" else None
            m = re.search(r"\bdiscriminator (\d+)", bare)
            copies = stands_for(int(m.group(1))) if m and line else 1
            continue
        m = re.match(r"\.section\s+([^,\s]+)", bare)
        if m or bare in (".text", ".data", ".bss"):
            section = m.group(1).strip('"') if m else bare
            fn = None
            continue
        m = re.match(r"([\w.$]+):", bare)
        if m:
            name = m.group(1)
            if name in known:
                fn = {"name": main if name == symbol else nice(name), "symbol": name, "start": len(rows), "section": section}
                functions.append(fn)
                line = None
            elif fn and re.match(r"\.LBB\d+_\d+$", name):
                rows.append({"label": name})
            continue
        if bare.startswith(".") or fn is None:
            continue
        op, _, args = bare.partition("\t") if "\t" in bare else bare.partition(" ")
        body = op + ("\t" + args.strip() if args.strip() else "")
        rows.append({"text": body, "op": op, "line": line, "does": copies, "vec": core.vector_kind("arm64", body) if arch == "arm64" else None})
    for i, f in enumerate(functions):
        f["end"] = functions[i + 1]["start"] if i + 1 < len(functions) else len(rows)
    goals = {target(r, arch) for r in rows if "text" in r}
    keep = [i for i, r in enumerate(rows) if "text" in r or r["label"] in goals]        # a label nothing jumps to only gets in the way
    at = {old: new for new, old in enumerate(keep)}
    where = [next((at[j] for j in range(i, len(rows)) if j in at), len(keep)) for i in range(len(rows))] + [len(keep)]
    for f in functions:
        f["start"], f["end"] = where[f["start"]], where[f["end"]]
    rows = [rows[i] for i in keep]
    functions = sorted((f for f in functions if f["end"] > f["start"]), key=lambda f: f["symbol"] != (symbol or main))
    return {"rows": rows, "functions": functions, "loops": loops(rows, functions, arch, main)}


def stands_for(discriminator):
    """How many passes of the source's loop one instruction does, after unrolling and vectorizing. The compiler writes it into the line table
    for profilers (-fdebug-info-for-profiling, which changes no code); the packing is LLVM's, in DebugInfoMetadata.h."""
    d = discriminator
    d = d >> 1 if d & 1 else d >> (14 if d & 0x40 else 7)
    if d & 1:
        return 1
    d >>= 1
    return ((d >> 1) & 0xfe0 | d & 0x1f if d & 0x20 else d & 0x1f) or 1


def nice(symbol):
    """kernel for _Z6kernelmPKfPf: C++ writes a function's types into its name."""
    m, name = re.match(r"_ZN?K?L?(?=\d)", symbol), symbol
    at = m.end() if m else len(symbol)
    while m and (n := re.match(r"L?(\d+)", symbol[at:])):
        name = symbol[at + n.end():at + n.end() + int(n.group(1))]
        at += n.end() + int(n.group(1))
        if not symbol.startswith("_ZN"):
            break
    return name


def target(row, arch):
    """The label a branch goes to, or None."""
    if BRANCH[arch].fullmatch(row.get("op", "")):
        return row["text"].split("\t")[-1].split(",")[-1].strip()
    return None


def callee(row, arch):
    """The function a call or a last jump goes to, or None."""
    if "text" not in row or not (CALL[arch].fullmatch(row["op"]) or BRANCH[arch].fullmatch(row["op"])):
        return None
    name = row["text"].split("\t")[-1].split(",")[-1].strip().split("@")[0]
    return name if re.fullmatch(r"[A-Za-z_][\w$]*", name) and not re.fullmatch(r"r\d+|x\d+|lr|ra|a\d|t\d|s\d+|ip", name) else None


def loops(rows, functions, arch, main="kernel"):
    """A branch back to a label above it makes a loop. The first in the list is the busiest guess: inner, in the kernel, the most vector work, the longest."""
    out = []
    for f in functions:
        at, spans = {}, {}
        for i in range(f["start"], f["end"]):
            r = rows[i]
            if "label" in r:
                at[r["label"]] = i
            elif target(r, arch) in at:
                spans[at[target(r, arch)]] = i
        got = [{"start": s, "end": e, "label": rows[s]["label"], "function": f["name"]} for s, e in spans.items()]
        for a in got:
            a["inner"] = not any(x is not a and a["start"] <= x["start"] and x["end"] <= a["end"] for x in got)
            body = [r for r in rows[a["start"]:a["end"] + 1] if "text" in r]
            a["instructions"], a["vector"] = len(body), sum(1 for r in body if r["vec"])
            a["elements"] = max(r["does"] for r in body) if a["inner"] else None      # an outer loop's passes hold a number of inner ones that only running shows
            a["lines"] = sorted({r["line"] for r in body if r["line"]})
        out += got
    return sorted(out, key=lambda x: (x["function"] != main, not x["inner"], -x["vector"], -x["instructions"]))


def disassembler(b):
    """objdump for this board's core: without its name some floating-point instructions come out as unknown."""
    return [tool("llvm-objdump"), "-d", *("-" + x for x in b["build"]["flags"] if x.startswith("-mcpu="))]


def addresses(b, out, tmp):
    """Each row's place and length in the object file, read back by the disassembler: they decide what a fetch from flash brings."""
    code, text, _ = core._call([*disassembler(b), "--no-show-raw-insn", "kernel.o"], tmp, 20)
    parts = re.split(r"^[0-9a-f]+ <([^>]+)>:\n", text, flags=re.M) if code == 0 else [""]
    listed = {}
    for name, body in zip(parts[1::2], parts[2::2]):
        got = [(int(m[1], 16), m[2]) for m in re.finditer(r"^\s*([0-9a-f]+):\s+(\S+)", body, re.M)]
        if not name.startswith((".LCPI", "$")):
            listed[name] = got
    for f in out["functions"]:
        rows = [r for r in out["rows"][f["start"]:f["end"]] if "text" in r]
        got = [x for x in listed.get(f["symbol"], []) if not x[1].startswith((".word", ".long", ".short", ".byte"))]
        spans, i = [], 0
        for r in rows:
            while i < len(got) and got[i][1].startswith("nop") and not r["op"].startswith("nop"):       # padding the assembler put in, so that a loop starts on a boundary
                i += 1
            two = 2 if out["arch"] == "riscv32" and r["op"] in ("call", "tail", "la", "lla") else 1
            if i + two > len(got):
                break
            spans.append((got[i][0], got[i + two][0] if i + two < len(got) else None))
            i += two
        if len(spans) != len(rows):
            continue
        for r, (a, z) in zip(rows, spans):
            r["at"], r["bytes"] = a, min(z - a, 8) if z is not None else 4 if out["arch"] == "arm64" else 2


# ---------------------------------------------------------------- how much of the chip it takes

def memory(b, out, tmp):
    """Code, constants, variables, stack and buffers, from the object file and the compiler's own stack report."""
    _, text, _ = core._call([tool("llvm-size"), "-A", "kernel.o"], tmp, 20)
    parts = {m[1]: int(m[2]) for m in re.finditer(r"^(\.\S+)\s+(\d+)\s+\d+$", text, re.M)}
    _, text, _ = core._call([tool("llvm-nm"), "-S", "--defined-only", "kernel.o"], tmp, 20)
    sizes = {m[2]: int(m[1], 16) for m in re.finditer(r"^[0-9a-f]+ ([0-9a-f]+) [TtWw] (\S+)$", text, re.M)}
    for f in out["functions"]:
        f["bytes"] = sizes.get(f["symbol"], 0)
    mine = [f for f in out["functions"] if f["name"] != "reference"]
    ram = [f for f in mine if where(b, f["section"]) == "ram"]
    su = Path(tmp, "kernel.su")
    frames = {}
    for t in su.read_text().splitlines() if su.exists() else []:
        name, size, how = t.rsplit("\t", 2)
        frames[nice(name.split(":")[-1])] = {"bytes": int(size), "fixed": how == "static"}
    total = lambda *names: sum(v for k, v in parts.items() if any(k == n or k.startswith(n + ".") for n in names))  # noqa: E731
    return {"kind": "modelled", "code": sum(f["bytes"] for f in mine), "ram_code": sum(f["bytes"] for f in ram), "constants": total(".rodata", ".srodata"),
            "variables": total(".data", ".sdata", ".bss", ".sbss"), "initial": total(".data", ".sdata"), "stack": {k: v for k, v in frames.items() if k != "reference"},
            "buffers": out["plan"]["bytes"], "n": out["plan"]["n"], "flash_size": value(b, "flash", "size"), "ram_size": value(b, "ram", "size"),
            "source": "llvm-size, llvm-nm and Clang's -fstack-usage on this build"}


def where(b, section):
    """Whether code in a section runs from flash or from RAM on this board; from memory, on one with an operating system."""
    code = b["code"]
    has = lambda key: any(section == x or section.startswith(x + ".") for x in code.get(key, ()))  # noqa: E731
    if code["runs"] == "flash":
        return "ram" if has("ram_sections") else "flash"
    if code["runs"] == "ram":
        return "flash" if has("flash_sections") else "ram"
    return "memory"


def flash(b, out):
    """What runs from flash, and the most its wait states could add. An upper bound for each case, from documented numbers: nothing was timed."""
    code = b["code"]
    if code["runs"] == "memory":
        return None
    got = {"kind": "modelled", "how": code["how"], "functions": [{"name": f["name"], "bytes": f["bytes"], "from": where(b, f["section"])} for f in out["functions"] if f["name"] != "reference"],
           "loop": None, "source": code["source"], "text": ""}
    main = next((x for x in out["loops"] if x["function"] == out["function"]), None)
    fn = next((f for f in out["functions"] if f["name"] == out["function"]), None)
    if not fn:
        return got
    if where(b, fn["section"]) == "ram":
        got["text"] = f"{out['function']} runs from RAM, so flash can't hold it up." + (f" {code['how']}." if code["runs"] == "ram" else "")
        return got
    fetch = code["fetch"]
    wait = fact(b, "flash", fetch["cycles"])
    if not wait or wait["value"] is None or not fetch["bytes"]:
        got["text"] = f"{out['function']} runs from flash. What a wait costs isn't known here: " + ((wait or {}).get("note") or "the board file doesn't say.")
        return got
    width, cost = fetch["bytes"], wait["value"]
    rows = [r for r in out["rows"][fn["start"]:fn["end"]] if "at" in r]
    pieces = lambda rs: len({k for r in rs for k in range(r["at"] // width, (r["at"] + r["bytes"] - 1) // width + 1)})  # noqa: E731
    got.update(width=width, cycles=cost, wait=wait, first=pieces(rows) * cost)
    size = value(b, fetch["cache"], "size") if fetch.get("cache") else None
    if main:
        inside = [r for r in out["rows"][main["start"]:main["end"] + 1] if "at" in r]
        got["loop"] = {"start": main["start"], "end": main["end"], "bytes": sum(r["bytes"] for r in inside), "reads": pieces(inside), "worst": pieces(inside) * cost,
                       "fits": None if not fetch.get("cache") or size is None else fn["bytes"] <= size}
    least = "at least " if fetch["cycles"].startswith("least") else ""
    text = f"{out['function']} runs from flash, {width} bytes a read, and a read that has to wait costs {least}{cost} cycles."
    if main:
        lp = got["loop"]
        if fetch.get("cache"):
            text += (f" The first time through, that is {least}{got['first']:,} cycles for its {fn['bytes']} bytes. After that it stays in the {size // 1024} KB cache, unless other code or data from flash pushes it out."
                     if lp["fits"] else f" The first time through, that is {least}{got['first']:,} cycles for its {fn['bytes']} bytes." + (" The cache's size isn't in the board file, so nothing is said about later passes." if size is None else
                     f" It is larger than the {size // 1024} KB cache, so it can wait again on every pass."))
        else:
            text += f" {'It' if main.get('whole') else 'Its main loop'} takes {lp['reads']} reads, so between 0 and {lp['worst']} cycles {'a call' if main.get('whole') else 'an iteration'}, as the chip's own fetch-ahead hides all of the waits or none."
    got["text"] = text
    return got


# ---------------------------------------------------------------- what to notice in the listing

_KINDS = {"f": "float", "d": "double"}
_DOES = {"add": "add", "sub": "subtract", "rsub": "subtract", "mul": "multiply", "div": "divide", "cmp": "compare"}


def helper(name):
    """What a compiler's own helper does, as (sort, words), or None: software floating point, division or 64-bit maths."""
    n = name or ""
    m = re.fullmatch(r"__aeabi_c?([fd])(add|sub|rsub|mul|div|cmp)\w*", n) or re.fullmatch(r"__(add|sub|mul|div)([sd])f3", n) or re.fullmatch(r"__(eq|ne|lt|le|gt|ge|unord)([sd])f2", n)
    if m:
        a, c = m.group(1), m.group(2)
        size = _KINDS.get(a) or {"s": "float", "d": "double"}[c]
        return "float", f"{size} {_DOES.get(c) or _DOES.get(a) or 'compare'}, in software"
    if re.fullmatch(r"__aeabi_(u?[il]2[fd]|[fd]2u?[il]z|f2d|d2f)|__(fix(uns)?[sd]f[sd]i|float(un)?[sd]i[sd]f|extendsfdf2|truncdfsf2)", n) or n in ("sqrtf", "sqrt"):
        return "float", "square root, in software" if "sqrt" in n else "number conversion, in software"
    if re.fullmatch(r"__aeabi_u?idiv(mod)?|__u?(div|mod)si3", n):
        return "divide", "32-bit divide, in software"
    if re.fullmatch(r"__aeabi_u?ldivmod|__u?(div|mod)di3", n):
        return "divide", "64-bit divide, in software"
    if re.fullmatch(r"__aeabi_(lmul|llsl|llsr|lasr)|__(mul|ashl|lshr|ashr)di3", n):
        return "long", "64-bit " + ("multiply" if "mul" in n else "shift") + ", in software"
    if re.fullmatch(r"(__aeabi_)?mem(cpy|move|set|clr|cmp)[48]?", n):
        return "copy", "a call to the C library"
    return None


def by_bytes(rows):
    """Rows where a wider number is read or written a byte at a time, as a core that can't do unaligned accesses must."""
    hit, runs = set(), {}
    for i, r in enumerate(rows):
        m = re.fullmatch(r"(ldrb|strb|lbu|lb|sb)\t(\w+), (?:\[(\w+)(?:, #(0x[0-9a-f]+|\d+))?\]|(0x[0-9a-f]+|\d+)\((\w+)\))", r.get("text", ""))
        if not m:
            continue
        key, off = (m[1][0], m[3] or m[6]), int(m[4] or m[5] or "0", 0)
        runs.setdefault(key, []).append((i, off))
    for got in runs.values():
        for k in range(len(got)):
            part = [x for x in got[k:k + 6] if x[0] - got[k][0] < 16]
            for low in {o for _, o in part}:
                four = [(i, o) for i, o in part if low <= o < low + 4]
                if len({o for _, o in four}) == 4:
                    hit.update(i for i, _ in four)
    return {i for i in hit if any("text" in r and re.match(r"(orrs?|adds?|or|lsls?|slli|lsrs?|srli|pack)\b", r["op"]) for r in rows[max(0, i - 12):i + 16])}


def mark(b, out):
    """Puts a word beside the rows that cost more than they look, and returns what to say of the kernel as a whole."""
    rows, sorts = out["rows"], {}
    fn = next((f for f in out["functions"] if f["name"] == out["function"]), None)
    for r in rows:
        got = helper(callee(r, out["arch"]))
        if got:
            r["flag"] = {"text": got[1], "level": "", "title": "A call to a routine, not one instruction"}
            r["soft"] = got[0]
    for i in by_bytes(rows):
        rows[i]["flag"] = {"text": "one byte of a wider number", "level": "", "title": "The compiler can't assume the address is aligned, and this core traps on a wide access that isn't"}
        rows[i]["soft"] = "unaligned"
    for r in rows[fn["start"]:fn["end"]] if fn else []:
        if r.get("soft"):
            sorts.setdefault(r["soft"], []).append(r["line"])
    said = []

    def on(sort):
        lines = sorted({x for x in sorts[sort] if x})
        return f"line{'s' if len(lines) > 1 else ''} {', '.join(map(str, lines[:6]))}" if lines else "lines unknown"
    if "float" in sorts:
        why = {"none": "This core has no floating-point unit", "single": "This core's floating-point unit does 32-bit numbers only"}.get(b["fpu"], "This core lacks the instruction")
        said.append({"sort": "float", "text": f"{why}, so each of these is a call to a routine: {on('float')}.", "try": "Use whole numbers in fixed point." if b["fpu"] == "none" else "Use float and constants such as 0.5f, or fixed point."})
    if "divide" in sorts:
        said.append({"sort": "divide", "text": f"Division here is a call to a routine: {on('divide')}.", "try": "Divide by a constant, or once outside the loop, or shift."})
    if "long" in sorts:
        said.append({"sort": "long", "text": f"64-bit maths here is a call to a routine: {on('long')}.", "try": "Keep the numbers in 32 bits where they fit."})
    if "unaligned" in sorts:
        said.append({"sort": "unaligned", "text": f"Wider numbers are put together a byte at a time: {on('unaligned')}.", "try": "Keep the data aligned, and read it through a pointer of its own type."})
    return said


# ---------------------------------------------------------------- how long a loop should take

def timing(b, built, start=None, end=None):
    """A loop's cycles: from LLVM's table for the core when it has one, else added up from the maker's manual."""
    if start is None:
        if not built["loops"]:
            raise Refused("There is nothing to time in this build.")
        start, end = built["loops"][0]["start"], built["loops"][0]["end"]
    if not isinstance(start, int) or not isinstance(end, int) or not 0 <= start <= end < len(built["rows"]):
        raise Refused("Choose a loop in the listing.")
    part = [(i, built["rows"][i]) for i in range(start, end + 1)]
    if not 0 < sum("text" in r for _, r in part) <= 600:
        raise Refused("The model takes a loop of 1 to 600 instructions.")
    got = documented(b, part) if b["timing"]["by"] == "documented" else modelled(b, part)
    clock = value(b, "core", "clock")
    got["whole"] = any(x.get("whole") and (x["start"], x["end"]) == (start, end) for x in built["loops"])
    if got["whole"]:
        got["assumes"] = "There is no loop, so this is every instruction of the function once, as if it were called again and again. " + got["assumes"]
    headline(got, next((x.get("elements") for x in built["loops"] if (x["start"], x["end"]) == (start, end)), None))
    got.update(start=start, end=end, warn=b["timing"]["warn"], source=b["timing"]["source"], clock=clock)
    return got


def headline(t, elements):
    """The time to show first. It is never one that is known to be too low: `cycles` to `most` is put right with the maker's own numbers, and
    where there are none `most` is None, for "at least". `model` keeps what LLVM's table or the plain sum said."""
    t["model"], low, high = t["cycles"], t["cycles"], t["most"]
    if t["low"]:
        t["limit"] = None               # what LLVM's table said holds the loop up is wrong with it
        low, high = round(low + sum(x["least"] for x in t["low"])), None if any(x["most"] is None for x in t["low"]) else round(high + sum(x["most"] for x in t["low"]))
    if not t["complete"]:
        high = None
    t.update(cycles=low, most=high, elements=elements, each=None if not elements else round(low / elements, 2), each_most=None if not elements or high is None else round(high / elements, 2))
    t["text_cycles"], t["text_each"] = span(low, high), span(t["each"], t["each_most"]) if elements else None


def span(low, high):
    """`28 to 68`, `at least 24` or `9`."""
    return f"at least {tidy(low)}" if high is None else tidy(low) if tidy(low) == tidy(high) else f"{tidy(low)} to {tidy(high)}"


def _table(name):
    return json.loads((HERE / "timing" / f"{name}.json").read_text(encoding="utf-8"))


def documented(b, part):
    """Cycles added up from a manual. It is a range when a branch may or may not be taken; calls are named and left out."""
    table, arch = _table(b["timing"]["table"]), b["build"]["arch"]
    rules = [(re.compile(x["op"]), re.compile(x["args"]) if x.get("args") else None, x) for x in table["rules"]]
    low = high = 0
    rows, calls, unknown, before = [], [], [], None
    last = max(i for i, r in part if "text" in r)
    top = next((r["label"] for _, r in part if "label" in r), None)
    for i, r in part:
        if "text" not in r:
            continue
        op, _, args = r["text"].partition("\t")
        goal = callee(r, arch)
        rule = next((x for o, a, x in rules if o.fullmatch(op) and (not a or a.search(args))), None)
        if goal and not (target(r, arch) or "").startswith("."):
            calls.append(goal)
        if not rule:
            unknown.append(op)
            continue
        each = rule.get("each", 0) * registers(args)
        least = most = rule["cycles"] + each
        if "taken" in rule:
            most = rule.get("most", rule["taken"])
            if i == last or target(r, arch) == top:            # the branch that makes it a loop is taken
                least = rule["taken"]
                most = least
        elif "most" in rule:
            most = rule["most"] + each
        if table.get("load_use") and before and re.search(rf"\b{before}\b", args if not op.startswith("s") or op.startswith(("sl", "sr", "su")) else args.split(",", 1)[-1]):
            least += table["load_use"]
            most += table["load_use"]
        before = args.split(",")[0].strip() if rule.get("load") else None
        low += least
        high += most
        rows.append({"row": i, "cycles": least, "most": most, "why": rule.get("why", "")})
    if unknown:
        raise Refused(f"{table['where']} gives no time for {', '.join(sorted(set(unknown)))}, so this loop has none.")
    names = [f"{calls.count(c)} × {c}" if calls.count(c) > 1 else c for c in dict.fromkeys(calls)]
    text = f"Added up from {table['where']}."
    if names:
        text += f" The calls in one pass, whose time depends on the library: {', '.join(names)}."
    return {"kind": "documented", "cycles": low, "most": high, "complete": not calls, "calls": names, "call_count": len(calls), "rows": rows, "low": [], "table": table["name"], "assumes": table["assumes"], "text": text,
            "instructions": len(rows), "ports": [], "timeline": []}


def registers(args):
    """How many registers a {list} names."""
    n = 0
    for x in re.sub(r"^.*\{|\}.*$", "", args).split(",") if "{" in args else []:
        m = re.fullmatch(r"\s*r(\d+)\s*-\s*r(\d+)\s*", x)
        n += int(m[2]) - int(m[1]) + 1 if m else 1
    return n


def modelled(b, part, iterations=100):
    """llvm-mca on one loop. The same sums as the CPU explorer's, for these cores' tables."""
    arch, cpu = b["build"]["arch"], b["timing"]["cpu"]
    calls = [callee(r, arch) for _, r in part if CALL[arch].fullmatch(r.get("op", ""))]
    if calls:
        raise Refused(f"This {'code' if part[0][1].get('label') is None else 'loop'} calls {', '.join(dict.fromkeys(c or 'a function' for c in calls))}, and the model can't see inside a call.")
    inside = {r["label"] for _, r in part if "label" in r}
    needed = {target(r, arch) for _, r in part if "text" in r} - {None} - inside
    lines, index, split = ([".syntax unified", ".thumb"] if arch == "thumb" else []), [], 0
    for i, r in part:
        if "label" in r:
            lines.append(r["label"] + ":")
            continue
        for text in core._split_writeback(r["text"]) if arch == "arm64" else [r["text"]]:
            lines.append("\t" + text)
            index.append(i)
        split += index[-2:] == [i] * 2
    lines += [f"{x}:" for x in sorted(needed)]
    with tempfile.TemporaryDirectory(prefix="emb-") as tmp:
        Path(tmp, "loop.s").write_text("\n".join(lines) + "\n")
        flags = [x for x in b["build"]["flags"] if x.startswith("-mattr")]
        code, out, err = core._call([tool("llvm-mca"), "-mtriple=" + b["build"]["triple"], "-mcpu=" + cpu, *flags, f"-iterations={iterations}", "-timeline", "-timeline-max-iterations=3",
                                     "-timeline-max-cycles=120", "-bottleneck-analysis", "-json", "loop.s"], tmp, 20)
    if code is None:
        raise Refused("The model took over 20 seconds, so it was stopped.")
    if code != 0:
        raise Refused(f"LLVM's model of the {b['timing']['table']} can't read this loop: " + next((x.split("error:", 1)[1].strip() for x in err.splitlines() if "error:" in x), "it failed") + ".")
    data = json.loads(out.replace("\\u0000", ""), strict=False)
    region = data["CodeRegions"][0]
    s, names, count = region["SummaryView"], [re.sub(r"[\x00.]+", ".", x).rstrip(".") for x in data["TargetInfo"]["Resources"]], len(index)
    use, per = [0.0] * len(names), {}
    for x in region["ResourcePressureView"]["ResourcePressureInfo"]:
        if x["InstructionIndex"] < count:
            use[x["ResourceIndex"]] += x["ResourceUsage"]
            per.setdefault(x["InstructionIndex"], {})[x["ResourceIndex"]] = round(x["ResourceUsage"], 2)
    info = {x["Instruction"]: x for x in region["InstructionInfoView"]["InstructionList"]}
    cycles = s["TotalCycles"] / s["Iterations"]
    ports = [{"name": f"{name} {names[:i].count(name) + 1}" if names.count(name) > 1 else name, "use": round(v, 2), "index": i} for i, (name, v) in enumerate(zip(names, use))]
    steps = [{"iteration": i // count, "row": index[i % count], "ready": t["CycleReady"], "dispatched": t["CycleDispatched"], "issued": t["CycleIssued"], "executed": t["CycleExecuted"], "retired": t["CycleRetired"]}
             for i, t in enumerate(region.get("TimelineView", {}).get("TimelineInfo", []))]
    text = "It takes every load from the nearest memory, every branch as predicted, and code that never waits."
    if arch == "thumb":
        text += " A real core also refills its pipeline after a taken branch, which isn't in here."
    low = undercounted(b, part)
    return {"low": low, "kind": "modelled", "cycles": round(cycles, 2), "most": round(cycles, 2), "complete": True, "calls": [], "call_count": 0, "ipc": round(s["IPC"], 2), "uops": round(s["TotaluOps"] / s["Iterations"], 1), "width": s["DispatchWidth"],
            "throughput": round(s["BlockRThroughput"], 2), "ports": [p for p in ports if p["use"] > 0.004], "limit": core.bottleneck(cycles, s, ports, {}), "rows": core._by_row(index, info, per), "timeline": steps,
            "table": b["timing"]["table"], "own": b["timing"]["own"], "instructions": count, "assumes": text,
            "text": f"{split} post-increment accesses are modelled as an access and an add, because llvm-mca charges the pointer update the load's whole latency." if split else ""}


def undercounted(b, part):
    """Instructions that LLVM's table is known to make too cheap on this board (timing.low in its file), with the maker's own time."""
    out = []
    for x in b["timing"].get("low", ()):
        n = sum(bool(re.fullmatch(x["op"], r.get("op", ""))) for _, r in part)
        if not n:
            continue
        text = f"LLVM's own figure is too low: it lets a {x['name']} start every {'cycle' if x['charged'] == 1 else str(x['charged']) + ' cycles'}, and this loop has {n}."
        text += f" The maker's manual says {x['cycles']} to {x['most']} cycles each, which is used here." if x["most"] else " The maker's time for one wasn't found, so this is only a lower bound."
        out.append({"text": text, "source": x["source"], "least": n * (x["cycles"] - x["charged"]) if x["most"] else 0, "most": n * (x["most"] - x["charged"]) if x["most"] else None})
    return out


def tidy(x):
    x = round(x, 2) if x < 100 else round(x)
    return f"{x:,.2f}".rstrip("0").rstrip(".")
