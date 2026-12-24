"""Every form a Tenstorrent program takes, as the document lower/FORMAT.md describes.

    python3 explorer.py lower FILE --on tt              either kind of file below, with its forms and passes to choose from
    python3 tt/lower.py FILE.c [--chip bh]              the explorer's kernels: C to RISC-V words and the Tensix instructions they push
    python3 tt/lower.py KERNEL.cpp --metal              a tt-metal compute kernel: what the unpack, math and pack cores each get
    python3 tt/lower.py --published matmul              the layers above, from what Tenstorrent has published

Prints JSON. Links between lines come from the compiler's own line records; a line without one is left alone.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE / "isa"), str(HERE.parent / "lower")]
import ttcore as tt  # noqa: E402

core = tt.core
CHIP = {"wh": "Wormhole", "bh": "Blackhole"}
STEP_TEXT = 8_000_000           # bytes of before and after to keep; past it, passes are names only
SAVED = HERE / "lowered"
GCC = ("Tenstorrent compiles kernels with its own GCC, which has the Vector Unit built in. It isn't installed here.",
       "Install tt-metal, or only its SFPI compiler, on a Linux machine, then build the kernel and read the .elf files it leaves in its kernel cache.")


def form(id, title, kind, language, parent, tool, command, text, origin, note=""):
    return {"id": id, "title": title, "kind": kind, "language": language, "from": parent, "tool": tool, "command": command, "text": text, "origin": origin, "note": note}


def pairs(found):
    """[(line of one form, line of the other)] as ranges, joining neighbours in the second form that came from one line."""
    out = []
    for a, b in sorted(set(found), key=lambda p: (p[1], p[0])):
        if out and out[-1][0][0] == a and out[-1][1][1] == b - 1:
            out[-1][1][1] = b
        else:
            out.append([[a, a], [b, b]])
    return out


def document(target, detail, file, function, source, forms, steps, links, missing):
    return {"format": 1, "target": {"name": target, "detail": detail}, "subject": {"file": file, "function": function, "digest": hashlib.sha256(source.encode()).hexdigest()},
            "forms": forms, "steps": steps, "links": [k for k in links if k["pairs"]], "missing": missing}


# ---------------------------------------------------------------- which source line each line came from

def marked(text, own):
    """Preprocessed code: the # markers give the file and line of what follows."""
    file, line = None, 0
    for n, s in enumerate(text.splitlines(), 1):
        if m := re.match(r'# (\d+) "([^"]*)"', s):
            file, line = m[2], int(m[1])
            continue
        if file == own and s.strip():
            yield line, n
        line += 1


def located(text, own):
    """LLVM IR: !dbg points at a location, which may have been inlined at another. The outermost one is the line the person wrote."""
    at, file, scope_file, scope_up = {}, {}, {}, {}
    for m in re.finditer(r"^!(\d+) = (?:distinct )?!(\w+)\((.*)\)$", text, re.M):
        n, kind, body = m[1], m[2], m[3]
        get = lambda k: (re.search(rf"\b{k}: !?(\d+)", body) or [None, None])[1]
        if kind == "DIFile":
            file[n] = re.search(r'filename: "([^"]*)"', body)[1]
        elif kind == "DILocation":
            at[n] = (int(get("line") or 0), get("scope"), get("inlinedAt"))
        else:
            scope_file[n], scope_up[n] = get("file"), get("scope")
    for n, s in enumerate(text.splitlines(), 1):
        m = re.search(r"!dbg !(\d+)", s)
        if not m or s.startswith("define") or m[1] not in at:
            continue
        line, scope, up = at[m[1]]
        while up:
            line, scope, up = at[up]
        while scope in scope_up and scope_file.get(scope) is None:
            scope = scope_up[scope]
        if line and file.get(scope_file.get(scope) or scope) == own:
            yield line, n


def outermost(where, own):
    """tensix.h:20:3 @[ kernel.c:9:5 ]: the last place named is where the person's code is."""
    last = re.findall(r"([^\s\[\]@]+):(\d+):\d+", where)
    return int(last[-1][1]) if last and Path(last[-1][0]).name == own and int(last[-1][1]) else None


def machine_lines(text, own):
    for n, s in enumerate(text.splitlines(), 1):
        if m := re.search(r"debug-location ![^;]*(?:::[^;]*)?; (.*)$", s):
            if line := outermost(m[1], own):
                yield line, n


def assembly_lines(text, own):
    line = None
    for n, s in enumerate(text.splitlines(), 1):
        bare = s.split("#")[0].strip()
        if bare.startswith(".loc"):
            line = outermost(s.partition("#")[2], own)
        elif re.match(r"[\w.$]+:|\.section|\.size|\.Lfunc_end", bare):
            line = None if not bare.startswith(".L") or bare.startswith(".Lfunc") else line
        elif line and bare and (not bare.startswith(".") or bare.startswith(".word")):
            yield line, n


# ---------------------------------------------------------------- the passes

def passes(err):
    """What -print-changed wrote: the module before any pass, the module after the last one, each function's last machine code, and the steps."""
    parts = re.split(r"^(?=(?:# )?\*\*\* IR )", err, flags=re.M)
    starts = [i for i, p in enumerate(parts) if "IR Dump At Start" in p[:60] and re.search(r"^; ModuleID = '[^']*\.bc'", p, re.M)]
    if not starts:
        return None, None, {}, [], False
    body = lambda p: p.partition("\n")[2].strip("\n")
    first = module = body(parts[starts[-1]])
    machine, late, steps, kept, cut = {}, {}, [], 0, False      # late: each function as code generation last printed it
    for p in parts[starts[-1] + 1:]:
        head = p.partition("\n")[0]
        m = re.match(r"(?:# )?\*\*\* IR (?:Dump|Deleted) After (.+?)(?: on (.+?))?( omitted because no change)? \*\*\*", head)
        if not m:
            continue
        name, on, same = m[1], m[2] or "", bool(m[3])
        fn = re.sub(r"^.* in function |[()]", "", on)
        step = {"form": "optimized", "name": f"{name} on {on}" if on else name, "changed": not same, "before": None, "after": None, "seconds": None}
        text = body(p)
        if "(" in name or re.search(r"machine|riscv", name, re.I):
            step["form"] = "machine" if machine or text.startswith("# Machine code") else "optimized"
        if not same and text:
            if text.startswith("# Machine code"):
                step.update(form="machine", before=machine.get(fn) or late.get(fn) or function(module, fn), after=text)
                machine[fn] = text
            elif "; ModuleID" in text[:200]:
                before, after = function(module, fn), function(text, fn)
                step.update(before=before, after=after) if before and after and before != after else step.update(before=module, after=text)
                module = text
            else:                                           # code generation prints the function alone
                before, after = late.get(fn) or function(module, fn), function(text, fn) or text
                step.update(before=before if before != after else None, after=after)
                late[fn] = after
            kept += len(step["before"] or "") + len(step["after"] or "")
            if kept > STEP_TEXT:
                step["before"] = step["after"] = None
                cut = True
        steps.append(step)
    return first, module, machine, steps, cut


def function(module, name):
    m = re.search(rf"^define [^\n]*@{re.escape(name)}\(.*?^}}$", module, re.M | re.S)
    return m[0] if m else None


# ---------------------------------------------------------------- the explorer's kernels

def _tool(tmp, *args):
    code, out, err = core._call([str(core.LLVM / args[0]), *args[1:]], tmp, 30, 60_000_000)
    if code:
        raise tt.Refused((err.strip().splitlines() or [f"{args[0]} failed."])[-1][:300])
    return out


def kernel(source, chip="bh", flags="-O2", lang="c", file=None):
    """The forms of one of the explorer's kernels, all from one build."""
    if chip not in tt.CHIPS:
        raise tt.Refused("Unknown chip.")
    if not (tt.source_dir() / "make.py").exists():
        raise tt.Refused("ttsim isn't set up yet. Run python3 explorer.py tt-setup.")
    p, own, mine = tt.plan(source), "kernel.cpp" if lang == "c++" else "kernel.c", core.check_flags(flags)
    names = {c: f"_Z{len(c)}{c}v" if lang == "c++" else c for c in p["cores"]}
    shown = " ".join(["clang", *tt.TARGET, *mine])
    forms, links, missing = [form("source", "Your source", "source", lang, None, "you", "", source, "emitted")], [], []

    def add(f, found):
        forms.append(f)
        links.append({"from": "source", "to": f["id"], "origin": "emitted", "pairs": pairs(found)})

    with tempfile.TemporaryDirectory(prefix="ttx-") as tmp:
        Path(tmp, own).write_text(source)
        Path(tmp, "tensix.h").write_text(tt.header(chip))
        fixed = [str(core.LLVM / "clang"), *tt.TARGET, "-ffreestanding", "-fno-pic", "-mcmodel=medany", "-mno-relax", "-fno-exceptions", "-I.", *mine, *tt._defines(p)]
        code, _, err = core._call([*fixed, "-ffunction-sections", "-fdata-sections", "-g1", "-save-temps=obj", "-mllvm", "-print-changed", "-mllvm", "-print-module-scope",
                                   "-c", own, "-o", "kernel.o"], tmp, 60, 60_000_000)
        if code is None:
            raise tt.Refused("The compiler took over 60 seconds, so it was stopped.")
        if code:
            found = [x["text"] for x in core._problems(err) if x["level"] == "error"]
            raise tt.Refused(found[0] if found else err[-300:])
        version = _tool(tmp, "clang", "--version").splitlines()[0]
        expanded = Path(tmp, "kernel.ii" if lang == "c++" else "kernel.i").read_text()
        add(form("expanded", "After the preprocessor", "expanded", lang, "source", version, f"{shown} -E {own}", expanded, "emitted",
                 "Each TTI_ macro is now a .word holding the instruction, turned left by two bits so the core can tell it from its own. Buffers are plain addresses in L1."), marked(expanded, own))
        tree = "".join(core._call([*fixed, "-fsyntax-only", "-fno-color-diagnostics", "-Xclang", "-ast-dump", "-Xclang", f"-ast-dump-filter={c}", own], tmp, 30, 60_000_000)[1] for c in p["cores"])
        if tree.strip():
            forms.append(form("tree", "What the compiler understood", "tree", "text", "expanded", version, f"{shown} -fsyntax-only -Xclang -ast-dump {own}", re.sub(r" 0x[0-9a-f]+", "", tree), "rebuilt",
                              "The functions you wrote, as a tree of statements. The compiler's memory addresses are left out. Its positions are beside each line."))
        first, last, machine, steps, cut = passes(err)
        if first:
            add(form("ir", "LLVM IR, before any optimization", "ir", "llvm", "expanded", version, f"{shown} -S -emit-llvm -Xclang -disable-llvm-passes {own}", first, "emitted"), located(first, own))
            add(form("optimized", "LLVM IR, optimized", "ir", "llvm", "ir", version, f"{shown} -S -emit-llvm {own}", last, "emitted", "The steps show each pass that made it. The last few, such as constant hoisting, run once this is written, as code generation starts; their results are in the steps."), located(last, own))
        if machine:
            text = "\n\n".join(machine.values())
            add(form("machine", "Machine instructions inside the compiler", "machine_ir", "mir", "optimized", version, f"{shown} -mllvm -print-changed -S {own}", text, "emitted",
                     "As the last pass that changed them left them. The steps show registers being chosen and instructions moved."), machine_lines(text, own))
        steps = [s for s in steps if any(f["id"] == s["form"] for f in forms)]
        if cut:
            missing.append({"title": "The text of the later passes", "why": f"The passes wrote over {STEP_TEXT // 1_000_000} MB, so the later ones are names only.", "how": "Look at a smaller function."})
        asm = Path(tmp, "kernel.s").read_text()
        add(form("assembly", "RISC-V assembly", "assembly", "riscv", "machine" if machine else "expanded", version, f"{shown} -S {own}", asm, "emitted", "All the cores' functions, still in one file."), assembly_lines(asm, own))
        script = tt.SCRIPT.replace(" *(.debug*)", "")            # keep the line records, which take no room on the tile
        for c in p["cores"]:
            for f, found, to, origin in _core(tmp, c, names[c], script, own, chip, version):
                if f["id"] not in [x["id"] for x in forms]:
                    forms.append(f)
                links.append({"from": to, "to": f["id"], "origin": origin, "pairs": pairs(found)})
    if last and f"i32 {0xFFE40000 - (1 << 32)} to ptr" in last:       # where a core writes an instruction it has put together
        missing.append({"title": "Instructions built while running", "why": "TT_ macros, in your code or in the helpers it calls, put the word together on the core, so no file holds it.",
                        "how": "Use the TTI_ spelling where the fields are known in advance."})
    missing.append({"title": "What the Tensix units do inside", "why": "How a unit carries out an instruction isn't published as code. The documentation describes the results.", "how": "Each instruction's page in the atlas says what is documented."})
    return document(CHIP[chip], shown, file or own, ", ".join(p["cores"]), source, forms, steps, links, missing)


def _core(tmp, c, symbol, script, own, chip, version):
    """One core's branch, as (form, pairs, linked from, origin): its linked words, then the Tensix instructions among them."""
    Path(tmp, f"{c}.S").write_text(tt.START.format(name=c, done=tt.DONE + 4 * list(tt.CORES).index(c), sync=tt.SYNC if c != "brisc" else ""))
    code, err = tt._clang(tmp, ["-c", f"{c}.S", "-o", f"{c}.start.o"])
    if code:
        raise tt.Refused(err[-300:])
    base = tt.CORES[c]
    Path(tmp, f"{c}.ld").write_text(script.format(base=base, end=base + tt.ROOM[c]))
    alias = ["--defsym", f"{c}={symbol}"] if symbol != c else []
    code, _, err = core._call([tt.linker(), "-m", "elf32lriscv", "--no-relax", "--gc-sections", "-e", "_start", "-T", f"{c}.ld", f"{c}.start.o", "kernel.o", *alias, "-o", f"{c}.elf"], tmp, 20)
    if code:
        raise tt.Refused((err.strip().splitlines() or ["The link failed."])[0][:300])
    dump = _tool(tmp, "llvm-objdump", "-d", "--no-print-imm-hex", f"{c}.elf")
    text = dump.partition("Disassembly of section")[2].partition("\n")[2].strip("\n") + "\n"
    # Constants share the section with the code, so only words inside a function can be instructions.
    code_at = [(int(a, 16), int(a, 16) + int(n)) for a, n in re.findall(r"Value: 0x([0-9A-Fa-f]+)\n\s+Size: (\d+)\n\s+Binding: \w+ [^\n]*\n\s+Type: Function", _tool(tmp, "llvm-readobj", "--symbols", f"{c}.elf"))]
    rows = {n: (int(m[1], 16), int(m[2] or m[3], 16)) for n, s in enumerate(text.splitlines(), 1)
            if (m := re.match(r"\s*([0-9a-f]+): (?:([0-9a-f]{8})\s|(?:[0-9a-f]{2} ){4}\s*\.word\s+0x([0-9a-f]{8})$)", s))}
    where = json.loads(_tool(tmp, "llvm-symbolizer", "--output-style=JSON", "--inlines", f"--obj={c}.elf", *(hex(a) for a, _ in rows.values()))) if rows else []
    source_line = {}
    for x in where:
        frame = (x.get("Symbol") or [{}])[-1]
        if Path(frame.get("FileName") or "").name == own and frame.get("Line"):
            source_line[int(x["Address"], 16)] = frame["Line"]
    title = tt.CORE_NAMES.get(c, c)
    out = [(form(f"words-{c}", f"{title}: the final words", "machine_code", "riscv", "assembly", version, f"llvm-objdump -d {c}.elf", text, "decoded",
             "This core's own program, linked at its address in L1. The disassembler doesn't know Tensix instructions, so it shows them as data."),
        [(source_line[a], n) for n, (a, _) in rows.items() if a in source_line], "source", "emitted")]
    lines, found, own_lines = [], [], []
    for n, (a, rot) in rows.items():
        if not any(lo <= a < hi for lo, hi in code_at) or rot & 3 == 3:
            continue
        word = rot >> 2 | (rot & 3) << 30
        got = tt.decode(chip, word)
        if got:
            lines.append(f"{a:8x}: {word:08x}  {got[0]:<14} " + " ".join(f"{k}={v}" for k, v in got[1]))
            found.append((n, len(lines)))
            if a in source_line:
                own_lines.append((source_line[a], len(lines)))
    if lines:
        text = "\n".join(line.rstrip() for line in lines) + "\n"
        f = (form(f"tensix-{c}", f"{title}: the Tensix instructions it pushes", "microcode", "tensix", f"words-{c}", f"ttcore.decode, ttsim {tt.TTSIM['tag']}'s table", "", text, "decoded",
                 "In the order they sit in the program. A loop pushes its instructions again each time round."))
        out += [(f, found, f"words-{c}", "decoded"), (f, own_lines, "source", "emitted")]
    return out



# ---------------------------------------------------------------- a tt-metal compute kernel

CORE = {"unpack": "UNPACK", "math": "MATH", "pack": "PACK"}


def compute(source, chip="bh", file="kernel.cpp", tree=None):
    """tt-metal compiles one compute kernel three times, once for each of these cores. This shows what each core is left with:
    kernel_main and the functions it calls, followed down until tt-metal's low-level kernels push instructions."""
    import build                                         # noqa: PLC0415  the atlas's builder has the headers
    tree = Path(tree or tt.HOME / f"tt-metal-{build.METAL['tag']}-headers")
    if not (tree / "tt_metal").exists():
        raise tt.Refused("tt-metal's headers aren't here yet. Run python3 tt/isa/build.py once; it fetches them from GitHub.")
    arch, root = build.ARCH[chip], tree / "tt_metal"
    ck, llk = root / f"hw/ckernels/{arch}/metal", root / f"tt-llk/tt_llk_{arch}"
    places = [root / "hw/inc", ck / "common", ck / "llk_io", ck / "llk_api", ck / "llk_api/llk_sfpu", llk / "common/inc", llk / "common/inc/sfpu", llk / "llk_lib", llk]
    forms, links, version = [form("source", "Your compute kernel", "source", "c++", None, "you", "", source, "emitted")], [], None
    for c, name in CORE.items():
        with tempfile.TemporaryDirectory(prefix="ttx-") as tmp:
            Path(tmp, "kernel.cpp").write_text(source)
            Path(tmp, "none/a/b").mkdir(parents=True)
            version = version or _tool(tmp, "clang", "--version").splitlines()[0]
            args = [str(core.LLVM / "clang++"), *tt.TARGET, "-std=c++17", "-E", "-nostdinc", f"-DTRISC_{name}", f"-DARCH_{'WORMHOLE' if chip == 'wh' else 'BLACKHOLE'}",
                    *(f"-I{d}" for d in places), "-Inone", "-Inone/a/b", "kernel.cpp", "-o", "kernel.ii"]
            absent = []
            while True:                                     # a header that isn't here is left empty, and named in the note
                code, _, err = core._call(args, tmp, 60)
                m = re.search(r"fatal error: '([^']+)' file not found", err)
                if not m or len(absent) > 200 or m[1].startswith("/"):
                    break
                f = (Path(tmp, "none/a/b" if m[1].startswith("../") else "none") / m[1]).resolve()
                if not f.is_relative_to(Path(tmp).resolve()):
                    break
                f.parent.mkdir(parents=True, exist_ok=True)
                f.write_text("")
                absent.append(m[1])
            if code:
                raise tt.Refused(next((x for x in err.splitlines() if "error:" in x), "The preprocessor failed.")[:300])
            text, found = _reached(Path(tmp, "kernel.ii").read_text(), str(tree))
        forms.append(form(f"for-{c}", f"{c.capitalize()} core: what is left of it", "expanded", "c++", "source", version, f"clang++ -E -DTRISC_{name} (and tt-metal's include folders)", text, "rebuilt",
                          f"The kernel and the functions it calls, from tt-metal {build.METAL['tag']}, after MATH(), PACK() and UNPACK() kept or dropped their contents. Found by name, so every overload is here. "
                          f"tt-metal's own build adds settings for the data formats. {len(absent)} headers of types and constants weren't here and were left empty."))
        links.append({"from": "source", "to": f"for-{c}", "origin": "emitted", "pairs": pairs(found)})
    title = "RISC-V code and Tensix instructions for each core"
    return document(CHIP[chip], f"tt-metal {build.METAL['tag']}, one build for each core", file, "kernel_main", source, forms, [], links, [{"title": title, "why": GCC[0], "how": GCC[1]}])


def _reached(text, tree):
    """The preprocessed file cut down to kernel_main and what it calls: (text, [(line of the kernel, line here)])."""
    lines, origin, file, line = [], [], "", 0
    for s in text.splitlines():
        if m := re.match(r'# (\d+) "([^"]*)"', s):
            file, line = m[2], int(m[1])
            continue
        lines.append(s)
        origin.append((file, line))
        line += 1
    # A definition starts at a line with a name and "(" outside any body, and ends where its braces close.
    functions, i, skip = {}, 0, {"if", "for", "while", "switch", "return", "sizeof", "static_assert", "__attribute__", "decltype", "alignas", "constexpr", "defined"}
    while i < len(lines):
        if not re.match(r"\s*(?:template|inline|static|constexpr|void|ALWI|\[\[|__attribute__|FORCE_INLINE)", lines[i]):
            i += 1
            continue
        depth, j, body, head = 0, i, False, ""
        while j < min(len(lines), i + 1500):
            bare = re.sub(r'"(?:\\.|[^"\\])*"|//.*', "", lines[j])
            head += "" if body else bare.partition("{")[0] + " "
            body = body or "{" in bare
            depth += bare.count("{") - bare.count("}")
            if depth <= 0 and (body or ";" in bare):
                break
            j += 1
        name = next((n for n in re.findall(r"\b([A-Za-z_]\w*)\s*\(", head) if n not in skip), None)
        if body and name and "namespace" not in head and not re.search(r"\b(struct|class|enum)\b", head.partition("(")[0].rpartition(">")[2]):
            functions.setdefault(name, []).append((i, j + 1))
            i = j + 1
        else:
            i = i + 1 if body else j + 1
    if "kernel_main" not in functions:
        raise tt.Refused("The kernel needs a kernel_main() function.")
    seen, queue = {"kernel_main"}, ["kernel_main"]
    for name in queue:
        for a, b in functions[name]:
            for n in re.findall(r"\b([A-Za-z_]\w*)\s*(?:<[^;{}]*?>\s*)?\(", "\n".join(lines[a + (name != "kernel_main"):b])):
                if n in functions and n not in seen:
                    seen.add(n)
                    queue.append(n)
    out, found, last = [], [], None
    for name in queue:
        for a, b in functions[name]:
            file = origin[a][0]
            where = "the kernel" if Path(file).name == "kernel.cpp" else file.removeprefix(tree).lstrip("/")
            if where != last:
                out += ["", f"// {where}"]
                last = where
            blank = False
            for n in range(a, b):
                if not lines[n].strip(" ;\t") and blank:        # the preprocessor leaves long gaps
                    continue
                blank = not lines[n].strip(" ;\t")
                out.append(lines[n].rstrip())
                if where == "the kernel" and not blank:
                    found.append((origin[n][1], len(out) - 1))      # the empty line at the top is dropped
    return "\n".join(out[1:]) + "\n", found


# ---------------------------------------------------------------- the layers above

def published(name=None):
    """A document made from what Tenstorrent has published, or the names there are."""
    if name is None:
        return sorted(f.stem for f in SAVED.glob("*.json"))
    if name not in published():
        raise tt.Refused(f"There is no published example called {name}. There are {', '.join(published())}.")
    return json.loads((SAVED / f"{name}.json").read_text())


# ---------------------------------------------------------------- for explorer.py lower (lower/ADDING.md)

TITLE = "Tenstorrent (Wormhole, Blackhole)"
SUFFIXES = ()                                   # ordinary C goes to the CPU unless --on tt says otherwise
NAMED = (".c", ".cc", ".cpp")
OPTIONS = {"flags": "the compiler's flags for a bare-metal kernel, -O2 unless you say"}
Refused = tt.Refused


def ready():
    if not (core.LLVM / "clang").exists():
        return False, "LLVM's clang isn't here. Run python3 explorer.py tt-setup, which says what to install."
    return True, ""


def targets(suffix):
    return {"bh": CHIP["bh"], "wh": CHIP["wh"]}


def lower(path, target, options):
    """A tt-metal compute kernel has kernel_main; anything else is one of the explorer's own bare-metal kernels."""
    path = Path(path)
    text = path.read_text(encoding="utf-8", errors="replace")
    if re.search(r"\bvoid\s+kernel_main\s*\(", text):
        if options:
            raise tt.Refused("A tt-metal kernel is shown as tt-metal builds it, so it takes no flags.")
        return compute(text, target, path.name)
    return kernel(text, target, options.get("flags", "-O2"), "c" if path.suffix.lower() == ".c" else "c++", path.name)


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("file", nargs="?")
    ap.add_argument("--chip", choices=tuple(CHIP), default="bh")
    ap.add_argument("--flags", default="-O2")
    ap.add_argument("--metal", action="store_true", help="the file is a tt-metal compute kernel")
    ap.add_argument("--published", metavar="NAME", help=" or ".join(published()))
    a = ap.parse_args()
    if not a.file and not a.published:
        ap.error("name a file, or --published NAME")
    try:
        if a.published:
            doc = published(a.published)
        else:
            text = Path(a.file).read_text()
            doc = compute(text, a.chip, Path(a.file).name) if a.metal else kernel(text, a.chip, a.flags, "c++" if a.file.endswith((".cpp", ".cc")) else "c", Path(a.file).name)
    except (tt.Refused, OSError) as err:
        sys.exit(str(err))
    json.dump(doc, sys.stdout, indent=1, ensure_ascii=False)
    print()
