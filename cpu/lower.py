"""The forms a CPU kernel takes, as a document in lower/FORMAT.md: from C, C++ or Python down to the bytes the processor reads.

C and C++: one build writes its own steps and its assembly (clang -print-changed, or GCC's -fdump options). That assembly, made into
bytes, is compared with the plain build the explorer shows. When they are the same, the forms are `emitted`; when not, `rebuilt`.
Where the compiler prints source locations inside a form, they become the links and leave the text, so two steps compare cleanly.

`python3 explorer.py lower` finds this file for .c, .cpp and .py (lower/ADDING.md), and the CPU explorer's server calls it.
"""
from __future__ import annotations

import concurrent.futures
import difflib
import hashlib
import json
import re
import struct
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.append(str(HERE))
import core  # noqa: E402
import pycore  # noqa: E402

TITLE = "CPU"
SUFFIXES = (".c", ".cc", ".cpp", ".cxx", ".py")
OPTIONS = {"compiler": "clang, apple-clang or gcc; for a .py file a Python version, such as 3.14",
           "flags": "the compiler's flags, -O3 unless you say",
           "function": "the function to follow, for C and C++: kernel or the only one, unless you say. FILE:FUNCTION means the same"}
Refused = core.Refused
TITLES = {"source": "Source", "preprocessed": "Preprocessed source", "ast": "Syntax tree", "ir": "LLVM IR, before optimization", "ir-opt": "LLVM IR, optimized",
          "ir-target": "LLVM IR, ready for the target", "mir": "Machine IR, first", "mir-final": "Machine IR, final", "generic": "GCC's syntax tree (GENERIC)", "gimple": "GIMPLE, first",
          "gimple-final": "GIMPLE, optimized", "rtl": "RTL, first", "rtl-final": "RTL, final", "asm": "Assembly", "bytes": "Machine code", "bytecode": "Bytecode",
          "specialized": "Specialized bytecode", "processor": "Processor instructions that ran"}
FORMS = {"clang": ("source", "preprocessed", "ast", "ir", "ir-opt", "ir-target", "mir", "mir-final", "asm", "bytes"),      # what a page can offer before it has a document
         "gcc": ("source", "preprocessed", "generic", "gimple", "gimple-final", "rtl", "rtl-final", "asm", "bytes"),
         "python": ("source", "ast", "bytecode", "specialized", "processor")}
MOST_TEXT = 24_000_000                          # the most that the steps' text may take, in characters
MINE = r"(?:^|/)kernel\.\w+$"                   # the kernel's own file, in a path a compiler prints
ROSETTA = {"title": "The ARM code Rosetta 2 makes from it", "how": "None that Apple documents.",
           "why": "This Mac runs x86 code by translating it first. The translations are kept where only the system can read them, and Apple documents no way to see them."}


def ready():
    """Whether this can run here, and if not, what to do."""
    if core.tools()["compilers"]:
        return True, ""
    return False, "There is no C compiler here. Install Apple's command line tools: xcode-select --install."


def targets(suffix):
    """What a file with this suffix can be built for, id to name, the usual one first."""
    if suffix == ".py":
        return {k: f"{'ARM' if t['arch'] == 'arm64' else 'x86'} {t['label']}" for k, t in pycore.TARGETS.items()}
    return {k: t["label"] for k, t in core.TARGETS.items()}


def choose(suffix, target, want=""):
    """The compiler that a wish means for this file, or the first one here."""
    if suffix == ".py":
        arch = pycore.TARGETS[target]["arch"]
        fits = [k for k, t in pycore.interpreters().items() if arch in t["archs"] and t["version"].startswith(want)]
        if not fits:
            raise Refused(f"No Python {want} here has an {'x86' if arch == 'x86_64' else 'ARM'} half.".replace("  ", " "))
        return fits[0]
    have = core.tools()["compilers"]
    if want and want not in have:
        raise Refused(f"There is no compiler {want} here. There is {', '.join(have)}.")
    return want or next(iter(have))


def lower(path, target, options):
    """The document for a file. `options` holds the keys of OPTIONS that were given."""
    path = Path(path)
    source, suffix = path.read_text(encoding="utf-8"), path.suffix.lower()
    compiler = choose(suffix, target, options.get("compiler", ""))
    if suffix == ".py":
        return python(source, compiler, target, path.name)
    return compiled(source, compiler, target, options.get("flags", "-O3"), "c" if suffix == ".c" else "c++", name=path.name, function=options.get("function"))


# ---------------------------------------------------------------- parts of a document

def _form(ident, kind, language, made_from, tool, command, text, origin, note=""):
    return {"id": ident, "title": TITLES[ident], "kind": kind, "language": language, "from": made_from, "tool": tool, "command": command, "text": text,
            "origin": origin, "note": note}


def _step(form, name, before=None, after=None):
    """A pass. With no text it changed nothing; with no `before` it made the form."""
    return {"form": form, "name": name, "changed": after is not None, "before": before, "after": after, "seconds": None}


def _join(rows):
    """Rows of (text, source line or None) as one text."""
    return "\n".join(t for t, _ in rows) + "\n"


def _links(to, rows, most, origin="emitted"):
    """Which lines of the source became which rows. Rows in a run from one source line are one pair."""
    pairs = []
    for i, (_, line) in enumerate(rows, 1):
        if not line or line > most:
            continue
        if pairs and pairs[-1][0][0] == line and pairs[-1][1][1] == i - 1:
            pairs[-1][1][1] = i
        else:
            pairs.append([[line, line], [i, i]])
    return {"from": "source", "to": to, "origin": origin, "pairs": pairs}


def _document(name, source, target, detail, forms, steps, links, missing, function="kernel"):
    room, cut = MOST_TEXT, 0
    for s in steps:
        room -= len(s["before"] or "") + len(s["after"] or "")
        if room < 0 and s["after"] is not None:
            s["before"] = s["after"] = None
            cut += 1
    if cut:
        missing.insert(0, {"title": f"The text of the last {cut} passes that changed something", "how": "Use a smaller kernel, or run the command shown for the form.",
                           "why": f"All the passes together print over {MOST_TEXT // 1_000_000} MB for this kernel, so these are here by name only."})
    return {"format": 1, "target": {"name": target, "detail": detail},
            "subject": {"file": name, "function": function, "digest": hashlib.sha256(source.encode()).hexdigest()},
            "forms": forms, "steps": steps, "links": [k for k in links if k["pairs"]], "missing": missing}


# ---------------------------------------------------------------- C and C++

def compiled(source, compiler="clang", target="arm-native", flags="-O3", lang="c", syntax="intel", name=None, function=None):
    """Every form of a C or C++ kernel, from the same compiler, flags and target as core.compile_kernel."""
    p = core.plan(source, lang, function, target)
    shown, source, function = source, p.get("source", source), p.get("function", "kernel")     # the build of a static function lets it be called
    cmd, tflags, tool, goal = core._base(compiler, target, lang)
    mine = core.check_flags(flags)
    clang, x86, riscv = tool["kind"] == "clang", goal["arch"] == "x86_64", goal["arch"] == "riscv64"
    style = ["-masm=intel"] if x86 and syntax == "intel" else []
    file = "kernel.cpp" if lang == "c++" else "kernel.c"
    base = [*cmd, *tflags, *mine, "-fno-exceptions"]
    assemble = [*(cmd[:cmd.index("-x")] if "-x" in cmd else cmd), *tflags, *mine]        # a .s isn't C++
    program = f"{tool['label']} {tool['version']}"
    typed = " ".join([Path(tool["path"]).name, *(c for c in cmd if c.startswith("--target")), *base[len(cmd):]])
    with tempfile.TemporaryDirectory(prefix="cpux-") as tmp:
        Path(tmp, file).write_text(source)

        def call(args, limit=4_000_000):
            code, out, err = core._call(args, tmp, 60, limit)
            if code is None:
                raise Refused("The compiler took over 60 seconds, so it was stopped.")
            if code != 0:
                found = [f"{name or file}:{x['line']}:{x['col']}: {x['text']}" for x in core._problems(err) if x["level"] == "error"]
                raise Refused("\n".join(found) or (err.strip().splitlines() or ["The build failed."])[-1][:300])
            return out, err
        call([*base, "-c", file, "-o", "plain.o"])
        nm = [str(core.LLVM / "llvm-nm"), "-j"] if riscv else ["/usr/bin/nm", "-j"]           # Apple's tools don't read RISC-V files
        symbol = next((s[not riscv:] for s in call([*nm, "plain.o"])[0].split() if (s[not riscv:] == p["symbol"] if p.get("symbol") else re.fullmatch(r"(?:kernel|_Z6kernel\w*)" if riscv else r"_(kernel|_Z6kernel\w*)", s))), None)
        if not symbol:
            raise Refused(f"The build has no function called {function}. If it is static or inline, the compiler left it out.")
        dumps = (["-fno-discard-value-names", "-mllvm", "-print-changed", "-mllvm", "-print-module-scope", "-mllvm", f"-filter-print-funcs={symbol}"] if clang
                 else ["-fdump-tree-all-lineno", "-fdump-rtl-all-lineno", "-dumpbase", "k"])
        ast = ["-fsyntax-only", "-Xclang", "-ast-dump", "-Xclang", f"-ast-dump-filter={function}", file]
        with concurrent.futures.ThreadPoolExecutor(3) as pool:
            build = pool.submit(call, [*base, *style, "-w", "-g1", *dumps, "-S", file, "-o", "kernel.s"], 200_000_000)
            expand = pool.submit(call, [*base, "-w", "-E", file], 40_000_000)
            tree = pool.submit(call, [*base, "-w", *ast], 40_000_000) if clang else None
            printed, expanded, tree = build.result()[1], expand.result()[0], tree and tree.result()[0]
        call([*assemble, "-c", "kernel.s", "-o", "kernel.o"])
        same = _code(Path(tmp, "plain.o").read_bytes()) == _code(Path(tmp, "kernel.o").read_bytes())
        coded = _disassembly(call([str(core.LLVM / "llvm-objdump") if riscv else "/usr/bin/objdump", "-d", "-l", *(["-r"] if riscv else []), *(["--x86-asm-syntax=intel"] if style else [] if x86 or riscv else ["--mattr=+all"]),
                                   "kernel.o" if same else "plain.o"], 40_000_000)[0])
        most, origin = len(source.splitlines()), "emitted" if same else "rebuilt"
        forms = [_form("source", "source", lang, None, "", "", shown, "emitted")]
        links, steps = [], []

        def add(ident, kind, language, rows, how, came=origin, note="", by=program):
            forms.append(_form(ident, kind, language, forms[-1]["id"], by, how, _join(rows), came, note))
            links.append(_links(ident, rows, most))
        add("preprocessed", "expanded", lang, _preprocessed(expanded), f"{typed} -E {file}", "rebuilt",
            "Every #include and macro written out. The lines that only say where the text came from are left out.")
        if clang:
            add("ast", "tree", "clang-ast", _syntax_tree(tree), " ".join([typed, *ast]), "rebuilt",
                f"Declarations with {function} in their name. The addresses Clang prints are left out, since they differ each time.")
            _llvm(printed, symbol, file, add, steps, " ".join([typed, "-g1", *dumps, "-S", file]))
        else:
            _gcc(tmp, add, steps, typed, file, symbol, function)
        text = {f["id"]: _bare(f["text"]).splitlines() for f in forms if f["id"] in ("ir-opt", "ir-target")}
        if len(text) == 2:
            links.append({"from": "ir-opt", "to": "ir-target", "origin": "matched", "pairs": _alike(*text.values())})
        asm = _assembly(Path(tmp, "kernel.s").read_text())
        add("asm", "assembly", "asm", asm, " ".join([typed, *style, "-S", file]), note="Lines that only carry debug information are left out.")
        add("bytes", "machine_code", "objdump", coded, f"{typed} -c {file} && objdump -d kernel.o", "decoded",
            "The bytes the processor reads, before linking, so the addresses of other functions and data are still blank."
            + (" They are the same as in a build that wrote no steps." if same else " Asking for the steps changed the build, so the forms above belong to one that differs from these bytes."), "objdump")
        if same:
            links.append({"from": "asm", "to": "bytes", "origin": "matched", "pairs": _one_to_one(asm, coded)})
    missing = [{**ROSETTA, "after": forms[-1]["id"]}] if x86 and "rosetta" in goal.get("runs_in", ["rosetta"]) else []
    missing.append({"title": "Micro-operations", "after": forms[-1]["id"], "how": "For a count on a named chip, see Pipeline model in the CPU explorer, which is llvm-mca's estimate.",
                    "why": "A processor splits instructions into smaller operations of its own. " + (
                        "Intel and AMD don't publish what those are, and this Mac runs Rosetta 2's translation instead of this code." if x86
                        else "Apple doesn't publish what its cores make of them." if goal["runs"] else "This Mac can't run this build, so there is nothing to look at.")})
    if goal.get("chip"):                        # an emulator runs instructions, not a chip's insides
        missing[-1]["why"] = f"A processor splits instructions into smaller operations of its own. This Mac has no {goal['label']}, and an emulator has none of a chip's insides."
    if clang and "ir-target" not in text:
        missing.insert(0, {"title": "LLVM IR, ready for the target", "after": "ir-opt", "how": f"{typed} -mllvm -print-after-all -S {file} prints all of it.",
                           "why": f"The code generator changes the IR once more before it chooses instructions, and {program} doesn't report those passes one by one."})
    if not clang:
        missing.insert(0, {"title": "GCC's passes over the whole program", "how": f"{typed} -fdump-ipa-all -c {file}",
                           "why": "GCC reports these (its IPA passes) in another form, without the whole function. What they changed shows up at the next pass here."})
    return _document(name or file, shown, f"{core.NAMES[goal['arch']]}, {goal['label']}", " ".join([program + ",", *tflags, *mine]), forms, steps, links, missing, function)


def _code(data):
    """An object file's code and constants by section, without debug or unwinding information. Mach-O, or ELF for RISC-V."""
    if data[:4] == b"\x7fELF":
        at, (size, count, names) = struct.unpack_from("<Q", data, 40)[0], struct.unpack_from("<HHH", data, 58)
        rows = [struct.unpack_from("<IIQQQQ", data, at + i * size) for i in range(count)]
        name = lambda r: data[rows[names][4] + r[0]:].split(b"\0", 1)[0].decode()          # noqa: E731
        return {name(r): r[5] if r[1] == 8 else data[r[4]:r[4] + r[5]] for r in rows if r[2] & 2 and r[5] and name(r) != ".eh_frame"}       # 2: takes memory; 8: zeros
    if data[:4] != b"\xcf\xfa\xed\xfe":
        raise Refused("The compiler wrote a kind of object file that this can't read.")
    out, at = {}, 32
    for _ in range(struct.unpack_from("<I", data, 16)[0]):
        command, size = struct.unpack_from("<II", data, at)
        if command == 0x19:                     # LC_SEGMENT_64, then its sections
            for i in range(struct.unpack_from("<I", data, at + 64)[0]):
                section, segment, _, length, offset, _, _, _, flags = struct.unpack_from("<16s16sQQIIIII", data, at + 72 + 80 * i)
                name = segment.rstrip(b"\0").decode(), section.rstrip(b"\0").decode()
                if name[0] in ("__TEXT", "__DATA") and name[1] != "__eh_frame" and length:
                    out[name] = length if flags & 0xff == 1 else data[offset:offset + length]       # 1: zeros, which aren't in the file
        at += size
    return out


def _preprocessed(text):
    rows, line, mine = [], 0, False
    for t in text.splitlines():
        if m := re.match(r'# (\d+) "([^"]*)"', t):
            line, mine = int(m[1]), bool(re.search(MINE, m[2]))
            continue
        if t.strip():
            rows.append((t, line if mine else None))
        line += 1
    return rows


def _syntax_tree(text):
    """Clang prints a place only where it differs from the one before, so the line is carried along."""
    rows, line, mine = [], None, False
    for t in text.splitlines():
        if not t.strip():
            continue
        start = None
        if m := re.match(r"\W*\w+ 0x[0-9a-f]+ (?:(?:prev|parent) 0x[0-9a-f]+ )*(<.*?>(?: (?:line:|col:|[^\s:<>]+:\d+:)\S+)?)", t):
            for i, at in enumerate(re.finditer(r"(?:(line)|(col)|([^\s:<>,]+)):(\d+)(?::\d+)?", m[1])):
                if at[3]:
                    mine = bool(re.search(MINE, at[3]))
                if not at[2]:
                    line = int(at[4])
                if not i:
                    start = line if mine else None
        rows.append((re.sub(r" 0x[0-9a-f]+", "", t), start))
    return rows


# --- LLVM: what -print-changed says

class _Metadata:
    """LLVM numbers its metadata and attributes afresh in every print. Here a thing keeps one number in every step, by what it says."""

    def __init__(self):
        self.numbers = {}

    def read(self, text):
        self.nodes = {k.removeprefix("attributes "): v for k, v in re.findall(r"^(![0-9]+|attributes #[0-9]+) = (.*)$", text, re.M)}
        self.names, self.places = {}, {}
        return self

    def says(self, node, above=()):
        if node in above or len(above) > 12:
            return "^"
        return re.sub(r"![0-9]+\b", lambda m: "(" + self.says(m[0], (*above, node)) + ")", self.nodes.get(node, "?"))

    def name(self, node):
        if node not in self.names:
            known = self.numbers.setdefault(node[0], {})
            self.names[node] = f"{node[0]}{known.setdefault(self.says(node), len(known))}"
        return self.names[node]

    def place(self, node):
        """The line of the kernel's own file a !DILocation is from. Code inlined from another file counts as the line that called it."""
        if node not in self.places:
            line, at = None, node
            for _ in range(40):
                m = re.match(r"(?:distinct )?!DILocation\((?:line: (\d+))?.*?scope: (![0-9]+)(?:, inlinedAt: (![0-9]+))?", self.nodes.get(at or "", ""))
                if not m:
                    break
                file = re.search(r"\bfile: (![0-9]+)", self.nodes.get(m[2], ""))
                name = file and re.search(r'filename: "([^"]*)"', self.nodes.get(file[1], ""))
                if name and re.search(MINE, name[1]):
                    line = int(m[1] or 0) or None
                    break
                at = m[3]
            self.places[node] = line
        return self.places[node]

    def rows(self, text):
        """The text without debug information, and each line's source line."""
        out, shown = [], set()
        for t in text.splitlines():
            if re.match(r"![0-9]+ = (distinct )?!DI|!llvm\.dbg\.", t):
                continue
            at = re.search(r"!dbg (![0-9]+)", t)
            t = re.sub(r",? !dbg ![0-9]+", "", t)
            t = re.sub(r'(?<![\w"@%.])[!#][0-9]+\b', lambda m: self.name(m[0]), t)
            if re.match(r"[!a].* = ", t) and t in shown:           # two loops can say the same thing, and then share a number
                continue
            shown.add(t)
            if t.strip() or out and out[-1][0].strip():
                out.append((t, self.place(at[1]) if at and not t.startswith("define") else None))
        while out and not out[-1][0].strip():
            out.pop()
        return out


def _function(rows, symbol):
    """The kernel's own part of a module, or nothing."""
    start = next((i for i, (t, _) in enumerate(rows) if t.startswith("define ") and f"@{symbol}(" in t), None)
    if start is None:
        return ""
    return _join(rows[start:next(i for i in range(start, len(rows)) if rows[i][0] == "}") + 1])


def _machine(text):
    """Machine-level IR. After one pass LLVM also numbers every line (16B, 32B, …), and those numbers go too."""
    rows, numbered = [], bool(re.search(r"^\d+B\t", text, re.M))
    for t in text.splitlines():
        at = re.search(r"; .*?\bkernel\.\w+:(\d+):\d+", t)
        if at:
            t = re.sub(r"; [^;]*:\d+:\d+(?: @\[.*)?$", "", t)
        if numbered:
            t = re.sub(r"^(\d+B)?\t", "", t)
        t = re.sub(r",? debug-location ![0-9]+", "", t).rstrip()
        if t or rows and rows[-1][0]:
            rows.append((t, int(at[1]) or None if at else None))
    while rows and not rows[-1][0]:
        rows.pop()
    return rows


def _bare(text):
    """LLVM IR without references to metadata and attributes, for prints that don't say what the numbers stand for."""
    return re.sub(r" [!#][0-9]+\b", "", text)


def _alike(a, b):
    """Lines that are the same in two texts, in order: a match worked out by comparing."""
    pairs = []
    for i, j, n in difflib.SequenceMatcher(None, a, b, autojunk=False).get_matching_blocks():
        pairs += [[[i + k + 1, i + k + 1], [j + k + 1, j + k + 1]] for k in range(n) if a[i + k].startswith("  ")]
    return pairs


def _llvm(text, symbol, file, add, steps, how):
    """What -print-changed wrote: LLVM IR from the optimizer, then as it is made ready for the target, then machine-level IR."""
    marks = list(re.finditer(r"^\*\*\* IR (?:(Dump At Start)|(?:Dump|Deleted) After (.*?)( omitted because no change| filtered out)?|Pass .*) \*\*\*$", text, re.M))
    meta, kept, last, stage = _Metadata(), {}, "", "ir-opt"
    for m, after in zip(marks, [*marks[1:], None]):
        body = text[m.end() + 1:after.start() if after else len(text)]
        if m[1]:
            kept["ir"] = kept["ir-opt"] = rows = meta.read(body).rows(body)
            last = _function(rows, symbol)
        if not m[2] or m[3] == " filtered out":
            continue
        name, _, where = m[2].rpartition(" on ")
        machine = not m[3] and re.match(r"\s*# Machine code for function", body)
        if stage == "ir-opt" and re.search(r"\([\w-]+\)$", name) and not machine:      # the code generator names its passes so
            stage, last = "ir-target", _bare(last)
        if where not in (symbol, file, f"({symbol})", "[module]"):
            name += " on " + re.sub(r" in function .*", "", where)
        now = ""
        if machine and ("FailedISel" in body or "\nbb.0" not in body):    # the quick way of choosing instructions didn't manage: LLVM starts again
            steps.append(_step("mir", name + ", given up and thrown away"))
            continue
        if machine:
            rows = _machine(body)
            now = _join(rows)
            kept["mir-final"] = rows
            if stage != "mir-final":            # the pass that chose the instructions made this form
                stage, kept["mir"], last = "mir-final", rows, now
                steps.append(_step("mir", name, after=now))
                continue
        elif not m[3] and stage == "ir-target":
            now = _bare(_function([(re.sub(r",? !dbg ![0-9]+", "", t), None) for t in body.splitlines()], symbol))
        elif not m[3]:
            rows = meta.read(body).rows(body)
            now = _function(rows, symbol)
            if now:
                kept[stage] = rows
        steps.append(_step(stage, name, last, now) if now and now != last else _step(stage, name))
        last = now or last
        if stage == "ir-target":
            kept[stage] = [(t, None) for t in last.splitlines()]
    if "ir" not in kept or "mir" not in kept:
        raise Refused("This compiler didn't print its steps.")
    same = "Debug information is left out, and each piece of metadata keeps one number in every step, so that two steps compare."
    only = " The steps follow the kernel: a pass that changed only another function counts as no change."
    for ident, kind, language, note in (
            ("ir", "ir", "llvm-ir", same), ("ir-opt", "ir", "llvm-ir", same + only),
            ("ir-target", "ir", "llvm-ir", "The kernel's function alone, after the code generator's own passes over LLVM IR. Debug information and references to metadata are left out."),
            ("mir", "machine_ir", "llvm-mir", "The kernel's function alone, as the target's own instructions with registers still to be chosen."),
            ("mir-final", "machine_ir", "llvm-mir", "The kernel's function alone, with registers chosen and instructions in their final order.")):
        if ident in kept:
            add(ident, kind, language, kept[ident], how, note=note)


# --- GCC: one file for each pass

def _gcc(tmp, add, steps, typed, file, symbol, function):
    dumps = sorted((int(m[1]), m[2], m[3], f) for f in Path(tmp).iterdir() if (m := re.fullmatch(r"k\.(?:c\w*\.)?(\d+)([tr])\.([\w.-]+)", f.name)))
    kept, last = {}, ""
    for _, letter, name, path in dumps:
        text = path.read_text(errors="replace")
        if name == "original":
            kept["generic"] = _located([t for t in text.splitlines() if not t.startswith(";; enabled")])
            continue
        parts, rows, now = re.split(r"^;; Function (?:\S.* )?\((\w+), funcdef.*\n", text, flags=re.M), [], ""
        for fn, body in zip(parts[1::2], parts[2::2]):
            got = (_rtl if letter == "r" else _gimple)(body)
            rows += [*got, ("", None)] if got else []
            if got and fn == symbol:
                now = _join(got)
        if name == "gimple":                    # the one file that doesn't say which function is which
            rows = _located(text.splitlines())
            m = re.search(r"^(?:__attribute__.*\n)?\S.*\b" + function + r" \(.*\)\n\{\n(?:.*\n)*?\}\n", _join(rows), re.M)
            now = m[0] if m else ""
        if not now:                             # statistics, or a pass that prints no code
            continue
        first, final = ("rtl", "rtl-final") if letter == "r" else ("gimple", "gimple-final")
        if first not in kept:
            kept[first] = rows
            if letter == "r":
                steps.append(_step(first, name, after=now))
        else:
            steps.append(_step(final, name, last, now) if now != last else _step(final, name))
        kept[final], last = rows, now
    if not {"generic", "gimple", "rtl"} <= kept.keys():
        raise Refused("This GCC didn't print its steps.")
    note = "Source locations are left out of the text."
    both = note + " So are the numbers of each instruction's two neighbours, which change whenever one is added."
    for ident, kind, language, option, more in (
            ("generic", "tree", "gimple", "-fdump-tree-original-lineno", note), ("gimple", "ir", "gimple", "-fdump-tree-gimple-lineno", note),
            ("gimple-final", "ir", "gimple", "-fdump-tree-all-lineno", note), ("rtl", "machine_ir", "gcc-rtl", "-fdump-rtl-expand-lineno", both),
            ("rtl-final", "machine_ir", "gcc-rtl", "-fdump-rtl-all-lineno", both)):
        add(ident, kind, language, kept[ident], f"{typed} -g1 {option} -S {file}", note=more)


def _located(lines):
    """Rows from lines that say [kernel.c:13:3] where each part is from."""
    rows = []
    for t in lines:
        at = re.search(r"\[(?:[^\[\]\s:]*/)?kernel\.\w+:(\d+):\d+[^\]]*\]", t)
        t = re.sub(r"\[[^\[\]\s:]+\.\w+:\d+:\d+(?: discrim \d+)?\] ?", "", t).rstrip()
        if t or rows and rows[-1][0]:
            rows.append((t, int(at[1]) if at else None))
    return rows


def _gimple(body):
    """The function itself, without what the pass says about its work above and below it."""
    lines = body.splitlines()
    start = next((i for i in range(len(lines) - 2, -1, -1) if lines[i + 1] == "{" and re.match(r"\S.*\(", lines[i])), None)
    return _located(lines[start:lines.index("}", start) + 1]) if start is not None and "}" in lines[start:] else []


def _rtl(body):
    """The chain of instructions, from the one that has none before it. The last such chain in the file is the pass's result."""
    lines = body.splitlines()
    start = next((i for i in range(len(lines) - 1, -1, -1) if re.match(r"\([\w/:]+ \d+ 0 \d+", lines[i])), None)
    rows, inside, first = [], False, 0
    for t in lines[start:] if start is not None else []:
        if re.match(r"\((insn|jump_insn|call_insn|debug_insn|jump_table_data|note|code_label|barrier)\b", t):
            inside, first = True, len(rows)
            t = re.sub(r"^(\([\w/:]+ \d+) \d+ \d+", r"\1", t)
        elif not (inside and t.startswith(" ")):
            inside = False
            continue
        at = re.search(r' "(?:[^"]*/)?kernel\.\w+":(\d+):\d+(?: discrim \d+)?', t)
        rows.append([re.sub(r" 0x[0-9a-f]{6,}(?= NOTE)", "", t.replace(at[0], "") if at else t).rstrip(), None])
        if at:
            for r in rows[first:]:
                r[1] = int(at[1])
    return [tuple(r) for r in rows]


# --- assembly and bytes

def _instruction(t):
    return t[:1] in (" ", "\t") and not t.strip().startswith((".", ";", "#", "//", "@"))


def _assembly(text):
    rows, line, files, skip = [], None, {}, False
    for raw in text.splitlines():
        bare = raw.strip()
        if re.match(r"\.(section|text|data|const|literal|cstring|subsections_via_symbols)\b", bare):
            skip = "__DWARF" in bare or bool(re.search(r"\.debug_|\.note|\.llvm", bare))
        if skip or not bare or bare.startswith(".cfi_sections"):
            continue
        if m := re.match(r'\.file\s+(\d+)\s+(?:"[^"]*"\s+)?"([^"]*)"', bare):
            files[m[1]] = m[2]
        elif m := re.match(r"\.loc\s+(\d+)\s+(\d+)", bare):
            line = int(m[2]) or None if re.search(MINE, files.get(m[1], "kernel.c")) else None
        else:
            if re.match(r"(?!\.)[A-Za-z_][\w.$]+:|\.globl", bare) and not re.match(r"L", bare):
                line = None
            rows.append((raw.rstrip(), line if _instruction(raw) else None))
    used = set(re.findall(r"\bL[\w$]+", "\n".join(t for t, _ in rows if not re.match(r"\.?L[\w$]+:", t))))
    # a label that only debug information asked for has no use left
    return [r for r in rows if not (m := re.match(r"\.?(L(?:tmp|func_begin|func_end|VL|FB|FE|BB|BE|BI|CFI|M|text|etext|cold|hot|FSB|FSE|SFDE|EFDE)\d*):", r[0])) or m[1] in used]


def _disassembly(text):
    rows, line = [], None
    for t in text.splitlines():
        if m := re.match(r"; (.*):(\d+)(?: \(discriminator \d+\))?$", t):
            line = int(m[2]) or None if re.search(MINE, m[1]) else None
        elif re.match(r"[0-9a-f]+ <.*>:$", t):
            line = None
            rows += [("", None)] * bool(rows and "<.L" not in t) + [(t, None)]
        elif m := re.match(r"\s*[0-9a-f]+:\s+R_RISCV_(\w+)\s+(\S+)", t):        # RISC-V leaves even its own branches to the linker: say where they go
            if m[1] != "RELAX" and rows:
                text = re.sub(r"0x[0-9a-f]+ <[^>]*>$", m[2], rows[-1][0])
                rows[-1] = (text if text != rows[-1][0] else f"{text}  # {m[2]}", rows[-1][1])
        elif re.match(r"\s*[0-9a-f]+:", t):
            rows.append((t.expandtabs(8).rstrip(), line))
    return rows


def _one_to_one(asm, coded):
    """Each instruction's line and its bytes, when there are as many of one as of the other. Padding the assembler adds has no line."""
    left, padded, right = [], set(), []
    for i, (t, _) in enumerate(asm, 1):
        if re.match(r"\s*\.(p2)?align", t):
            padded.add(len(left))
        elif _instruction(t):
            left.append(i)
    for j, (t, _) in enumerate(coded, 1):
        if not re.match(r"\s*[0-9a-f]+:", t):
            continue
        filler = len(right) in padded and re.search(r"\s(nop\w*|data16|int3|udf)\b|xchg\s+ax, ax", t)
        if not filler or len(right) < len(left) and re.match(r"\s*nop", asm[left[len(right)] - 1][0]):
            right.append(j)
    return [[[a, a], [b, b]] for a, b in zip(left, right)] if len(left) == len(right) else []


# ---------------------------------------------------------------- Python

def python(source, compiler, target, name="kernel.py"):
    """Every form of a Python kernel. The last ones come from a run, in the explorer's sandbox."""
    built = pycore.compile_kernel(source, compiler, target)
    if not built["ok"]:
        raise Refused("\n".join(f"{name}:{x['line']}:{x['col']}: {x['text']}" for x in built["problems"]))
    goal, tool = pycore._pick(compiler, target)
    arch, number = goal["arch"], tuple(map(int, tool["version"].split(".")[:2]))
    program, typed = f"Python {tool['version']}", f"arch -{arch} python{number[0]}.{number[1]}"
    with tempfile.TemporaryDirectory(prefix="cpux-") as tmp:
        pycore._put(tmp, source)
        tree = [tuple(x) for x in json.loads(pycore._python(tmp, tool, arch, ["tree", "kernel.py"], 40))]
    most, first = len(source.splitlines()), _bytecode(built)
    forms = [_form("source", "source", "python", None, "", "", source, "emitted"),
             _form("ast", "tree", "python-ast", "source", program, f"{typed} -m ast {name}", _join(tree), "rebuilt", "One part of the program a line."),
             _form("bytecode", "bytecode", "bytecode", "ast", program, f"{typed} -m dis {name}", _join(first), "decoded",
                   "What Python's compiler makes, read back by Python's dis module. The numbers are each instruction's place in the bytecode.")]
    links, steps, missing = [_links("ast", tree, most), _links("bytecode", first, most)], [], []
    try:
        ran = pycore.steps(source, compiler, target)
    except Refused as err:
        again = "Choose another Python, or change the kernel so that it runs."
        missing += [{"title": "Specialized bytecode", "why": f"Python rewrites its bytecode while it runs, and this run wasn't recorded: {err}", "how": again}] if number >= (3, 11) else []
        missing.append({"title": "Processor instructions that ran", "why": str(err), "how": again})
    else:
        asm, now = f"python3 explorer.py asm {name}" + (" --x86" if arch == "x86_64" else ""), first
        if number >= (3, 11):
            now = _bytecode(built, ran["became"])
            forms.append(_form("specialized", "bytecode", "bytecode", "bytecode", program, asm, _join(now), "recorded",
                               "What Python had rewritten the bytecode into after 200 calls, to suit the types it saw."))
            steps.append(_step("specialized", "Specialization, while running", _join(first), _join(now)) if now != first else _step("specialized", "Specialization, while running"))
            same = [[[i, i], [i, i]] for i, (t, _) in enumerate(now, 1) if re.match(r" *\d+  ", t)]
            links += [_links("specialized", now, most, "recorded"), {"from": "bytecode", "to": "specialized", "origin": "recorded", "pairs": same}]
        rows, pairs = _processor(built, ran, now)
        note = (f"One call at n = {ran['n']}. Under each bytecode instruction is the commonest way through it. These are the instructions of the interpreter, "
                "and of the C functions it calls. They weren't made from your source.")
        note += " The call was longer than the most that is recorded, so this is its first part." if ran["over"] else ""
        note += f" Python's own counts differ for {len(ran['differs'])} bytecode instructions, so treat those with care." if ran["differs"] else ""
        above = forms[-1]["id"]
        forms.append(_form("processor", "machine_code", "asm", above, program, asm, _join(rows), "recorded", note))
        links += [_links("processor", rows, most, "recorded"), {"from": above, "to": "processor", "origin": "recorded", "pairs": pairs}]
    missing += [{"title": "Machine code made from your source", "how": "Write the kernel in C or C++ to see machine code of its own.",
                 "why": "Python makes none here. Its interpreter is a C program that reads the bytecode and runs its own instructions for each one."},
                {"title": "Steps inside Python's compiler", "why": "Python tidies the bytecode as it makes it, but only gives the result.", "how": "None in a normal Python."}]
    missing += [{**ROSETTA, "after": forms[-1]["id"]}] if arch == "x86_64" else []
    missing.append({"title": "Micro-operations", "after": forms[-1]["id"], "how": "None that Apple documents.",
                    "why": "A processor splits instructions into smaller operations of its own. Apple doesn't publish what its cores make of them."})
    return _document(name, source, f"{'x86' if arch == 'x86_64' else 'ARM'} {goal['label']}", program, forms, steps, links, missing)


def _bytecode(built, became=None):
    rows, starts = [], {f["start"]: f["name"] for f in built["functions"]}
    for i, r in enumerate(built["rows"]):
        if i in starts:
            rows += [("", None)] * bool(rows) + [(f"{starts[i]}:", None)]
        if "text" in r:
            op = (became or {}).get(r["in"], {}).get(str(r["at"]), r["op"])
            rows.append((f"{r['at']:>6}  {op:<34}{r['text'].partition(chr(9))[2]}".rstrip(), r["line"]))
        else:
            rows.append((f"  {r['label']}:", None))
    return rows


def _processor(built, ran, listed):
    """What the processor ran under each bytecode instruction, and which row of the bytecode each part belongs to."""
    rows, pairs = [], []
    spots = [i for i, (t, _) in enumerate(listed, 1) if re.match(r" *\d+  ", t)]
    for spot, r in zip(spots, (r for r in built["rows"] if "text" in r)):
        o = ran["ops"].get(r["in"], {}).get(str(r["at"]))
        if not o:
            continue
        start, last = len(rows) + 1, None
        ways = f", the commonest of {o['ways']} ways" if o["ways"] > 1 else ""
        said = [f"# {' '.join(listed[spot - 1][0].split())}   ran {o['times']:,}x, {o['instructions'] / o['times']:.0f} instructions each{ways}"]
        for c in (ran["code"][i] for i in o["path"]):
            if c["in"] != last:
                s, last = ran["symbols"][c["in"]] if c["in"] is not None else {"name": "", "image": "unknown"}, c["in"]
                said.append(f"{s['name'] or 'no name'}:  # {s['image']}")
            offset = "" if c["offset"] is None else f"+{c['offset']:#x}"
            said.append(f"{offset:>10}  " + c["text"].expandtabs(12))
        if o["length"] > len(o["path"]):
            said.append(f"{'':12}# and {o['length'] - len(o['path']):,} more")
        rows += [(t, r["line"]) for t in said]
        pairs.append([[spot, spot], [start, len(rows)]])
    return rows, pairs
