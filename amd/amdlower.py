"""Every form an AMD kernel takes, from its source to its bytes, as one document (lower/FORMAT.md).

    python3 amd/amdlower.py kernel.cl [--chip gfx942] [--flags=-O3] [--kernel NAME] > steps.json

Two builds with the same inputs. The first makes the listing and prints the program where one form becomes the next, so those forms are
`emitted`. The second prints it after every pass, without debug information, since with it one large kernel took half a minute.
"""
from __future__ import annotations

import argparse
import concurrent.futures
import hashlib
import json
import re
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))
import amdcore as a  # noqa: E402

MOST_STEPS = 8_000_000          # characters of before and after in one document; the passes past it keep their names only
# Where the first build prints the program: (what the dump is called, the form it is).
POINTS = "annotation-remarks,safe-stack,finalize-isel,machine-scheduler,virtregrewriter,stack-frame-layout"
MISSING = [
    ("Selection DAG", "LLVM shows the graph it selects instructions from only when it was built with its own debug checks, and Homebrew's wasn't.",
     "An LLVM built with -DLLVM_ENABLE_ASSERTIONS=ON prints it with -mllvm -debug-only=isel."),
    ("AMD's device library", "ROCm links its own bitcode for maths and work-item functions before optimising. It isn't on this computer, so gpu.h stands in for it.",
     "Install ROCm on Linux, or its device libraries, and build without -nogpulib."),
    ("Linked code object", "The bytes here are from before the last link, so addresses of other symbols are still empty (relocations).",
     "Link with ld.lld -shared, which comes with ROCm, or with brew install lld."),
    ("What the GPU does with an instruction", "AMD publishes no form below the instructions: how a compute unit breaks them up inside isn't documented.", ""),
]


def _llvm(*options):
    return [y for x in options for y in ("-mllvm", x)]


GONE = " Debug information is left out: the links to your lines hold it."


def dumps(text):
    """[(pass, function or None, what was printed)] from -print-after and -print-before."""
    out, parts = [], re.split(r"^(?:; |# )?(\*\*\* IR (?:Dump|Pass) .*)$", text, flags=re.M)
    for head, body in zip(parts[1::2], parts[2::2]):
        m = re.match(r"\*\*\* IR Dump (?:After|Before) (?:\d+-)?(.+?)(?: on (.+?))? \*\*\*:?(?: \(function: (.+?)\))?$", head)
        if m:
            out.append((m[1], m[2] if m[2] and m[2] != "[module]" else m[3], body.strip("\n")))
    return out


def machine(text):
    return re.search(r"^# Machine code for function (\S+?):", text, re.M)


def only(text, name):
    """One function out of a printed module or machine function, without debug information. None when it isn't there."""
    m = machine(text)
    if m:
        if m[1] != name:
            return None
        rows = [re.sub(r",? ?debug-location [^,;]*(?:;.*)?$|(?:, )?debug-instr-number \d+", "", re.sub(r"^(?:\d+B)?\t", "", x)).rstrip() for x in text.splitlines()]
        return "\n".join(x for x in rows if x.strip() and "DBG_VALUE" not in x)
    m = re.search(rf'^define [^\n]*@"?{re.escape(name)}"?\(.*?^}}$', text, re.M | re.S)
    if not m:
        return None
    return "\n".join(x for x in re.sub(r", !dbg !\d+", "", m[0]).splitlines() if "#dbg_" not in x)


def same(text):
    """The text with the numbers that LLVM gives out again at every print taken away."""
    return re.sub(r"[!#]\d+", "#", text)


def steps(text, name, forms):
    """The passes that worked on one function. `forms` is [form id for the optimiser, for code generation's IR, for machine code]."""
    out, last, where, room, cut = [], None, 0, MOST_STEPS, 0
    for i, (title, fn, body) in enumerate(dumps(text)):
        now = only(body, name)
        if i == 0:
            last = now                                   # the dump before the first pass
            continue
        if fn is not None and fn != name and now is None:
            continue
        if where == 0 and re.search(r"\([\w-]+\)$", title):       # code generation names its passes "Title (id)"
            where = 1
        if machine(body):
            where = 2
        if now is None or title.startswith("DummyCGSCC"):
            continue
        first = where == 2 and last is not None and not machine(last)
        changed = last is not None and same(now) != same(last)
        step = {"form": forms[1 if first else where], "name": title, "changed": changed, "before": None, "after": None, "seconds": None}
        if changed:
            if room > len(last) + len(now):
                step["before"], step["after"] = last, now
                room -= len(last) + len(now)
            else:
                cut += 1
            last = now
        out.append(step)
    return out, cut


# ---------------------------------------------------------------- which line became which

def ir_lines(text, file):
    """{line of the module's text: line of the source}, from its !dbg marks. An inlined call counts for the line that made it."""
    nodes = {}
    for m in re.finditer(r"^!(\d+) = (?:distinct )?!(\w+)\((.*)\)$", text, re.M):
        nodes[m[1]] = (m[2], dict(re.findall(r'(\w+): (!\d+|\d+|"[^"]*")', m[3])))

    def in_file(scope, seen=0):
        kind, x = nodes.get((scope or "").lstrip("!"), ("", {}))
        if kind == "DIFile":
            return x.get("filename", "").strip('"').rpartition("/")[2] == file
        return seen < 40 and bool(kind) and in_file(x.get("file") or x.get("scope"), seen + 1)

    def source(ref):
        for _ in range(40):
            kind, x = nodes.get(ref, ("", {}))
            if kind == "DISubprogram":
                return int(x.get("line", 0)) if in_file(x.get("file")) else None
            if kind != "DILocation":
                return None
            if in_file(x.get("scope")):
                return int(x.get("line", 0)) or None
            ref = x.get("inlinedAt", "").lstrip("!")
        return None
    out = {}
    for n, line in enumerate(text.splitlines(), 1):
        m = re.search(r"!dbg !(\d+)", line)
        if m and not line.startswith("!"):
            out[n] = source(m[1])
    return {k: v for k, v in out.items() if v}


def mir_lines(text, file):
    out = {}
    for n, line in enumerate(text.splitlines(), 1):
        places = re.findall(rf"{re.escape(file)}:(\d+):\d+", line.partition("debug-location")[2])
        if places and int(places[0]):
            out[n] = int(places[0])
    return out


def plain(text, lines):
    """A form without its debug information, which the links now hold, and those links' lines counted in the shorter text."""
    out, nodes = [], dict(re.findall(r"^(!\d+) = (.*)$", text, re.M))
    for n, x in enumerate(text.strip("\n").splitlines(), 1):
        if re.search(r"^\s*DBG_(VALUE|LABEL|INSTR_REF)|^\s*#dbg_|^!llvm\.dbg\.", x):
            continue
        x = re.sub(r",? debug-location !\d+", "", re.sub(r"(debug-location !\d+.*?);[^;]*:\d+:\d+.*$", r"\1", x))
        out.append((n, re.sub(r"(, )?debug-instr-number \d+|,? !dbg !\d+", "", x).rstrip()))
    keep, todo = set(), [r for _, x in out if not re.match(r"!\d+ = ", x) for r in re.findall(r"!\d+", x)]
    while todo:                                          # the metadata that what is left still names
        r = todo.pop()
        if r not in keep and not re.match(r"(distinct )?!DI", nodes.get(r, "!DI")):
            keep.add(r)
            todo += re.findall(r"!\d+", nodes[r])
    gone = re.compile("|".join(rf"(?:, )?{r}\b" for r in nodes if r not in keep) or r"(?!)")
    text, moved = [], {}
    for n, x in out:
        m = re.match(r"(!\d+) = ", x)
        if m and m[1] not in keep or not x and (not text or not text[-1]):
            continue
        text.append(gone.sub("", x) if m else x)          # a loop's own metadata also names its places
        if n in lines:
            moved[len(text)] = lines[n]
    return "\n".join(text), moved


def ast_lines(text, file):
    """Clang prints a place in short: the file only when it changes, then the line only when it changes, then the column."""
    out, here, line = {}, None, 0
    for n, row in enumerate(text.splitlines(), 1):
        first = None
        head = re.match(r"^[\s|`-]*\w+ 0x[0-9a-f]+ (.*)$", row)
        if not head:
            continue
        span = re.search(r"<((?:[^<>]|<[^<>]*>)*)>((?: (?:[^\s:]+:\d+:\d+|line:\d+:\d+|col:\d+)(?= |$))?)", head[1])
        for m in re.finditer(r"(?:(line)|(col)|([^\s,<>:]+)):(\d+)(?::(\d+))?", span[0] if span else ""):
            if m[1]:
                line = int(m[4])
            elif m[3]:
                here, line = m[3].rpartition("/")[2], int(m[4])
            if first is None:
                first = (here, line)
        if first and first[0] == file and first[1]:
            out[n] = first[1]
    return out


def marker_lines(text, file):
    """{line of the preprocessed text: line of the source}, from the # marks in it."""
    out, here, line = {}, None, 0
    for n, row in enumerate(text.splitlines(), 1):
        m = re.match(r'^# (\d+) "([^"]*)"', row)
        if m:
            line, here = int(m[1]), m[2].rpartition("/")[2]
            continue
        if here == file and row.strip():
            out[n] = line
        line += 1
    return out


def link(source, to, lines, height, origin="emitted"):
    """A link from {line in `to`: line of the source}. Neighbours that came from the same line make one pair."""
    pairs = []
    for n, s in sorted(lines.items()):
        if not 1 <= s <= height:
            continue
        if pairs and pairs[-1][0][0] == s and pairs[-1][1][1] == n - 1:
            pairs[-1][1][1] = n
        else:
            pairs.append([[s, s], [n, n]])
    return {"from": source, "to": to, "origin": origin, "pairs": pairs}


# ---------------------------------------------------------------- the document

def document(source, chip="gfx942", flags="-O3", lang="cl", kernel=None, file=None):
    mine = a.check(source, chip, flags, lang)
    name = a.LANGS[lang]["file"]
    how, said = a.command(chip, lang, mine), a.said_command(chip, lang, mine)
    with tempfile.TemporaryDirectory(prefix="amdx-") as tmp:
        Path(tmp, name).write_text(source)
        Path(tmp, "b").mkdir()
        Path(tmp, "b", name).write_text(source)
        ask = {"real": (tmp, [*how, "-g", *_llvm("-print-before-pass-number=1", f"-print-after={POINTS}", "-print-module-scope"), "-S", name, "-o", "kernel.s"]),
               "passes": (f"{tmp}/b", [*how, *_llvm("-print-before-pass-number=1", "-print-after-all", "-print-module-scope"), "-S", name, "-o", "kernel.s"]),
               "ast": (tmp, [*how, "-fsyntax-only", "-Xclang", "-ast-dump", "-fno-color-diagnostics", name]),
               "pre": (tmp, [*how, "-E", name])}
        with concurrent.futures.ThreadPoolExecutor(2) as pool:      # two at once: this may be a busy computer
            done = {k: pool.submit(a.clang, where, args, 60) for k, (where, args) in ask.items()}
            got = {k: f.result() for k, f in done.items()}
        code, _, err = got["real"]
        if code:
            found = [x["text"] for x in a.core._problems(err) if x["level"] == "error"]
            raise a.Refused(found[0] if found else "The build failed.")
        asm = Path(tmp, "kernel.s").read_text()
        code, _, more = a.clang(tmp, ["-target", a.TRIPLE, f"-mcpu={chip}", "-c", "kernel.s", "-o", "kernel.o"])
        if code:
            raise a.Refused("The assembler failed: " + more[-300:])
        other = Path(tmp, "b/kernel.s").read_text() if not got["passes"][0] else ""
        dump = a.tool(tmp, "llvm-objdump", "-d", "--no-leading-addr", "kernel.o")
        descriptor = a.tool(tmp, "llvm-objdump", "-D", "-j", ".rodata", "kernel.o") if ".amdhsa_kernel" in asm else ""
    listed = a.listing(asm, chip, name)
    names = re.findall(r"^\s*\.amdhsa_kernel (\S+)", asm, re.M)
    if not names:
        raise a.Refused("There is no kernel here.")
    if kernel and kernel not in names:
        raise a.Refused(f"There is no kernel called {kernel}. There are: {', '.join(names)}.")
    kernel = kernel or names[0]
    clang = f"clang {a.version()}"

    # ---- the forms
    forms, links, height, ink = [], [], len(source.splitlines()), "c++" if lang == "hip" else "c"

    def form(id_, title, kind, language, parent, command, text, origin="emitted", note="", tool=clang):
        if text and text.strip():
            text = text.replace(str(a.INCLUDE), "amd/include").replace(str(Path(tmp).resolve()), ".").replace(tmp, ".")      # nobody's own folders
            forms.append({"id": id_, "title": title, "kind": kind, "language": language, "from": parent, "tool": tool, "command": command,
                          "text": text.strip("\n") + "\n", "origin": origin, "note": note})
            return True
        return False
    said_on = f"{said} -g -S {name} -o kernel.s"
    parent = "source"
    form("source", "Source", "source", ink, None, "", source, note="", tool="")
    text = got["pre"][1]
    if not got["pre"][0] and form("preprocessed", "Preprocessed source", "expanded", ink, "source", f"{said} -E {name}", text, "rebuilt", "Macros are gone and gpu.h is in front, with its place marked by lines that begin with #."):
        links.append(link("source", "preprocessed", marker_lines(forms[-1]["text"], name), height))
        parent = "preprocessed"
    tree = re.sub(r" 0x[0-9a-f]+", "", got["ast"][1])
    if not got["ast"][0] and form("ast", "Syntax tree", "tree", "clang-ast", parent, f"{said} -fsyntax-only -Xclang -ast-dump {name}", tree, "rebuilt",
                                  "What Clang understood. The part before your first line is gpu.h and the language's own types. Addresses in memory are left out."):
        links.append(link("source", "ast", ast_lines(got["ast"][1].strip("\n"), name), height))
        parent = "ast"
    points, opt, prep = dumps(err), None, None
    first = points[0][2] if points else ""
    for title, _, body in points[1:]:
        if title == "AnnotationRemarksPass":
            opt = body
        elif "(safe-stack)" in title:
            prep = body
    for id_, title, body, option, note in (
            ("llvm", "LLVM IR, as Clang writes it", first, "-print-before-pass-number=1", "Before any optimisation."),
            ("llvm-opt", "LLVM IR, optimised", opt, "-print-after=annotation-remarks", "After the optimiser, before anything is chosen for one GPU's instructions."),
            ("llvm-codegen", "LLVM IR, ready for instructions", prep, "-print-after=safe-stack", "Control flow is structured here: branches that lanes may disagree on become changes of the exec mask.")):
        body, lines = plain(body or "", ir_lines((body or "").strip("\n"), name))
        if form(id_, title, "ir", "llvm-ir", parent, f"{said_on} -mllvm {option} -mllvm -print-module-scope", body, note=note + GONE):
            links.append(link("source", id_, lines, height))
            parent = id_
    mir = {}
    for title, _, body in points:
        m = machine(body)
        if m and m[1] == kernel:
            mir[re.search(r"\(([\w-]+)\)$", title)[1]] = body      # the register rewriter runs three times; the last one counts
    for id_, title, key, note in (
            ("mir", "Machine IR, instructions chosen", "finalize-isel", "AMD instructions with as many registers as they like (%0, %1, …)."),
            ("mir-scheduled", "Machine IR, scheduled", "machine-scheduler", "Reordered to hide latency without using more registers than a wave should."),
            ("mir-registers", "Machine IR, registers given", "virtregrewriter", "Real registers: $sgpr for the whole wave, $vgpr for each lane."),
            ("mir-final", "Machine IR, final", "stack-frame-layout", "With the wait instructions, hazards' gaps and long branches put in.")):
        body, lines = plain(mir.get(key, ""), mir_lines(mir.get(key, "").strip("\n"), name))
        if form(id_, title, "machine_ir", "llvm-mir", parent, f"{said_on} -mllvm -print-after={key}", body, note=note + GONE + (f" Only {kernel}." if len(names) > 1 else "")):
            links.append(link("source", id_, lines, height))
            parent = id_

    shown, where = [], {}                                # the assembly as the page lists it, without debug directives
    for f in listed["functions"]:
        shown.append(f["name"] + ":")
        for i in range(f["start"], f["end"]):
            r = listed["rows"][i]
            shown.append(r["label"] + ":" if "label" in r else "\t" + r["text"])
            if "text" in r:
                where[i] = len(shown)
    text = "\n".join(shown + [""] + [x for x in re.findall(r"^\t\.amdhsa_kernel.*?\.end_amdhsa_kernel", asm, re.M | re.S)])
    form("asm", "Assembly", "assembly", "asm", parent, said_on, text, note="The instructions and each kernel's settings. Debug directives are left out.")
    links.append(link("source", "asm", {where[i]: r["line"] for i, r in enumerate(listed["rows"]) if r.get("line")}, height))
    a.place(listed["rows"], listed["functions"], dump)
    text, pairs = [], []
    for i, r in enumerate(listed["rows"]):
        if "bytes" in r:
            text.append(f"{r['address']:06x}: {r['bytes']:<18} {r['text'].replace(chr(9), ' ')}")
            pairs.append([[where[i], where[i]], [len(text), len(text)]])
    missing = [{"title": t, "why": w, "how": h} for t, w, h in MISSING]
    if form("bytes", "Bytes", "machine_code", "asm", "asm", "llvm-objdump -d kernel.o", "\n".join(text), "decoded", "Each instruction's address and 32-bit words, read back from the object.", f"llvm-objdump {a.version()}"):
        links.append({"from": "asm", "to": "bytes", "origin": "decoded", "pairs": pairs})
    else:
        missing.append({"title": "Bytes", "why": "The object's instructions couldn't be matched with the listing.", "how": ""})
    if descriptor:
        body = descriptor[descriptor.find(".amdhsa_kernel"):] if ".amdhsa_kernel" in descriptor else ""
        form("descriptor", "Kernel descriptor", "machine_code", "asm", "asm", "llvm-objdump -D -j .rodata kernel.o", body, "decoded",
             "The 64 bytes the GPU's command processor reads to start a wave: registers, memory and which values arrive in them.", f"llvm-objdump {a.version()}")

    # ---- the passes
    found, cut, have = [], 0, {f["id"] for f in forms}
    if got["passes"][0]:
        missing.append({"title": "Passes", "why": "The second build, which prints them, failed.", "how": ""})
    else:
        ops = [[r.get("text") for r in listed["rows"]], [r.get("text") for r in a.listing(other, chip, name)["rows"]]]
        ids = [next((x for x in want if x in have), "asm") for want in (("llvm",), ("llvm-opt", "llvm"), ("mir",))]
        found, cut = steps(got["passes"][2], kernel, ids)
        note = "" if ops[0] == ops[1] else " The build that printed the passes had no debug information, and its final code differs a little."
        if cut:
            note += f" The last {cut} passes that changed something have no text: the kernel is too large to keep every version."
        if note:
            for f in forms:
                if f["id"] in ids:
                    f["note"] = (f["note"] + note).strip()
    return {"format": 1, "target": {"name": f"{a.CHIPS[chip]['label']} ({chip})", "detail": f"{a.CHIPS[chip]['family']}, {said}"},
            "subject": {"file": file or name, "function": kernel, "digest": hashlib.sha256(source.encode()).hexdigest()},
            "forms": forms, "steps": found, "links": links, "missing": missing}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("file")
    ap.add_argument("--chip", default="gfx942", choices=list(a.CHIPS))
    ap.add_argument("--flags", default="-O3")
    ap.add_argument("--kernel")
    args = ap.parse_args(argv)
    try:
        doc = document(Path(args.file).read_text(), args.chip, args.flags, "hip" if args.file.endswith(".hip") else "cl", args.kernel, args.file)
    except a.Refused as err:
        raise SystemExit(str(err)) from err
    json.dump(doc, sys.stdout, indent=1)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
