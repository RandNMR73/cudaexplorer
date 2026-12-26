"""The forms a Metal compute kernel takes, as a document in lower/FORMAT.md: from Metal C++ through AIR (Apple's LLVM IR) to the bytes the GPU runs.

Everything comes from Apple's own tools with manual pages in Xcode: `metal`, `metallib`, `metal-tt` (turns AIR into a chip's machine code), `metal-objdump`, and
`dwarfdump` for the line table inside that code. Apple gives no disassembler for its GPUs, so the machine code is shown as bytes with the line each came from.
"""
from __future__ import annotations

import hashlib
import re
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / "perf/backends/metal"
if str(BACKEND) not in sys.path:
    sys.path.append(str(BACKEND))
import metal_run as R  # noqa: E402

TITLE = "Apple GPU"
SUFFIXES = (".metal",)
OPTIONS = {"flags": "the compiler's flags, such as -O2 or -fno-fast-math", "function": "the kernel to follow, when the file has several"}
MOST_TEXT = 24_000_000


class Refused(Exception):
    """Something the person can act on, in plain words."""


def ready():
    if sys.platform != "darwin":
        return False, "Apple's Metal compiler runs on a Mac."
    try:
        for t in ("metal", "metallib"):
            R.find(t)
    except R.Unavailable as err:
        return False, f"{err} Install Xcode from the App Store."
    return True, ""


def targets(suffix):
    """What this Mac's compiler makes machine code for, its own GPU first."""
    own = R._tool([R.find("metal-arch")]).stdout.split() if ready()[0] else []
    name = {"applegpu_g13g": "M1", "applegpu_g14g": "M2", "applegpu_g15g": "M3", "applegpu_g16g": "M4"}
    ids = own[:1] or ["applegpu_g15g"]
    return {i: f"Apple GPU {i.replace('applegpu_', '')}" + (f" ({name[i]})" if i in name else "") for i in ids + [x for x in name if x not in ids]}


def call(command, cwd=None, fine=False):
    r = R._tool([str(c) for c in command], cwd=cwd)
    if r.returncode and not fine:
        raise Refused(f"{Path(command[0]).name} failed:\n{r.stderr.strip()[:2000]}")
    return r


def clean(text):
    """IR without what only points at other places, so that two steps differ only where the code does."""
    text = re.sub(r"(, )?!(dbg|tbaa|alias\.scope|noalias|llvm\.loop|srcloc) !\d+", "", text)
    return re.sub(r" #\d+(?=( \{)?$)", "", text, flags=re.M).rstrip() + "\n"


def functions(text):
    """{name: its text} for every function a module defines."""
    return {m[1]: m[0] for m in re.finditer(r"^define [^\n]*?@([\w.$]+)\([^\n]*\{\n.*?^\}", text, re.M | re.S)}


def lines_of(air, names, mine):
    """The functions' text, and which source line each of its lines came from: `mine` tells the person's own file."""
    import metal_air
    meta = {m[1]: m[2] for m in re.finditer(r"^(!\d+) = (?:distinct )?(.*)$", air, re.M)}
    reader = metal_air.Kernel.__new__(metal_air.Kernel)     # only its reading of locations
    reader.meta, reader.toolchain = meta, "/usr/metal/"
    whole, pairs = [], []
    for name in names:
        body = functions(air)[name].splitlines()
        for x in body:
            at = reader.where(x)
            whole.append(x)
            if at[1] and mine(at[0]):
                pairs.append((len(whole), at[1]))
        whole.append("")
    return clean("\n".join(whole)), pairs


def passes(text, name):
    """[(pass, what it worked on, the function's text after it or None when it changed nothing)] from what -print-changed wrote."""
    out = []
    for part in re.split(r"^\*\*\* ", text, flags=re.M)[1:]:
        head, _, body = part.partition("\n")
        m = re.match(r"IR Dump After (.+?) on (.+?)(?: \*\*\*| omitted because (no change).*)$", head)
        if not m:
            if head.startswith("IR Dump At Start"):
                out.append(("start", "", functions(body).get(name)))
            continue
        out.append((m[1], m[2], None if m[3] else functions(body).get(name)))
    return out


def machine(folder, lib, name, arch):
    """(text of the machine code, [(its line, source file, source line)], its size) from metal-tt's output."""
    script, out = folder / "pipe.mtlp-json", folder / "native.gpubin"
    script.write_text('{"pipelines": {"compute_pipelines": [{"compute_function": "%s"}]}}' % name)
    version = re.match(r"\d+\.\d+", __import__("platform").mac_ver()[0])
    system = version[0] if version else "15.0"
    call([R.find("metal-tt"), "-arch", arch, "-platform_version", "macos", system, system, lib, script, "-o", out], cwd=folder)
    table = call([R.find("metal-objdump"), "--build-table=object", out]).stdout
    m = re.search(r"^\[0\][^(]*\(file offset:(\d+), size:(\d+)\)", table, re.M)
    if not m:
        raise Refused("metal-objdump didn't say where the machine code is.")
    inner = folder / "native.o"
    data = out.read_bytes()
    inner.write_bytes(data[int(m[1]):int(m[1]) + int(m[2])])
    dump = call([R.find("metal-objdump"), "-s", "--section=__text", inner], fine=True).stdout
    code = bytearray()
    for at, words in re.findall(r"^ ([0-9a-f]{4,}) ((?:[0-9a-f]{2,8} ){1,4})", dump, re.M):
        code[int(at, 16):] = bytes.fromhex(words.replace(" ", ""))
    names = dict((int(a, 16), s) for a, s in re.findall(r"^([0-9a-f]+) \w (\S+)$", call([R.find("metal-nm"), inner], fine=True).stdout, re.M))
    table = call([R.find("dwarfdump"), "--debug-line", inner], fine=True).stdout
    files, dirs = {}, {int(i): d for i, d in re.findall(r'include_directories\[\s*(\d+)\] = "([^"]*)"', table)}
    for i, f, d in re.findall(r'file_names\[\s*(\d+)\]:\s*name: "([^"]*)"\s*dir_index: (\d+)', table):
        files[int(i)] = f if f.startswith("/") or int(d) == 0 else f"{dirs.get(int(d), '')}/{f}"
    rows = [(int(a, 16), int(n), files.get(int(f), "")) for a, n, f in re.findall(r"^0x([0-9a-f]+)\s+(\d+)\s+\d+\s+(\d+) ", table, re.M)]
    cuts = sorted({0, len(code), *names, *(a for a, _, _ in rows)})
    text, links = [], []
    for a, b in zip(cuts, cuts[1:]):
        if a in names:
            text.append(f"{names[a]}:")
        row = next((r for r in reversed(rows) if r[0] <= a), None)
        for i in range(a, b, 16):
            part = bytes(code[i:min(b, i + 16)])
            text.append(f"  {i:04x}  " + " ".join(part[j:j + 2].hex() for j in range(0, len(part), 2)))
            if row and row[1]:
                links.append((len(text), row[2], row[1]))
    return "\n".join(text) + "\n", links, len(code)


def lower(path, target, options):
    """The document for a .metal file."""
    path = Path(path).resolve()
    source = path.read_text(encoding="utf-8")
    flags, tool = options.get("flags", "").split(), R.version()
    if any(not f.startswith("-") or f.startswith(("-o", "-fplugin", "-Xclang", "-mllvm", "-B")) for f in flags):
        raise Refused("Give only flags of the compiler that start with a dash, and none that names an output or a plug-in.")
    import metal_air
    with tempfile.TemporaryDirectory(prefix="lower-metal-") as tmp:
        folder = Path(tmp)
        try:
            air = R.air(path, flags)
            kernel = metal_air.Kernel(air, options.get("function"))
        except (R.Unavailable, metal_air.Cant) as err:
            raise Refused(str(err)) from err
        name, metal = kernel.function, R.find("metal")
        shown = f"xcrun metal {' '.join(flags)}".strip()

        def mine(f):
            return bool(f) and Path(f).name == path.name

        def form(id, title, kind, language, parent, command, text, origin, note=""):
            return {"id": id, "title": title, "kind": kind, "language": language, "from": parent, "tool": tool, "command": command, "text": text, "origin": origin, "note": note}
        forms = [form("source", "Source", "source", "metal", None, "", source, "emitted")]
        links, missing, steps = [], [], []
        made = call([metal, "-E", "-P", *flags, path], cwd=path.parent).stdout.strip()
        if made:
            forms.append(form("preprocessed", "Preprocessed source", "expanded", "metal", "source", f"{shown} -E -P {path.name}", made + "\n", "rebuilt",
                              "Apple's own headers are compiled beforehand, so they stay as a name here."))
        tree = call([metal, "-fsyntax-only", "-Xclang", "-ast-dump", "-Xclang", f"-ast-dump-filter={name}", "-fno-color-diagnostics", *flags, path], cwd=path.parent, fine=True).stdout
        # the filter also takes names that only contain this one
        tree = "\n".join(x for x in re.split(r"^(?=Dumping )", tree, flags=re.M) if x.startswith(f"Dumping {name}:"))
        tree = re.sub(r"\s0x[0-9a-f]+", "", tree).strip()
        if tree and len(tree) < MOST_TEXT:
            forms.append(form("ast", "Syntax tree", "tree", "text", "source", f"{shown} -fsyntax-only -Xclang -ast-dump {path.name}", tree + "\n", "rebuilt"))
        first = call([metal, "-S", "-emit-llvm", "-gline-tables-only", "-Xclang", "-disable-llvm-passes", *flags, path, "-o", "-"], cwd=path.parent).stdout
        own = [n for n in functions(first) if n == name] + [n for n, body in functions(first).items() if n != name and any(mine(kernel_file(first, x)) for x in body.splitlines()[:1])]
        for id, title, module, names, command in (("air", "AIR, before optimization", first, own, "-S -emit-llvm -Xclang -disable-llvm-passes"), ("air-opt", "AIR, optimized", air, [name], "-S -emit-llvm")):
            text, pairs = lines_of(module, names, mine)
            forms.append(form(id, title, "ir", "llvm", "source" if id == "air" else "air", f"{shown} {command} {path.name} -o -", text, "rebuilt" if id == "air" else "emitted",
                              "AIR is Apple's form of LLVM IR. Its instructions are documented by LLVM, and Apple's own functions (@air.…) are not."))
            links.append({"from": "source", "to": id, "origin": "emitted", "pairs": [[[b, b], [a, a]] for a, b in pairs]})
        log = call([metal, "-c", *flags, path, "-o", folder / "steps.air", "-mllvm", "-print-changed", "-mllvm", f"-filter-print-funcs={name}"], cwd=path.parent, fine=True).stderr
        if len(log) < MOST_TEXT:
            now = None
            for what, _, after in passes(log, name):
                after = clean(after) if after else None
                if what == "start":
                    now = after
                    continue
                changed = after is not None and now is not None and after != now
                steps.append({"form": "air-opt", "name": what, "changed": changed, "before": now if changed else None, "after": after if changed else None, "seconds": None})
                now = after or now
        obj, lib = folder / "k.air", folder / "k.metallib"
        call([metal, "-c", "-gline-tables-only", *flags, path, "-o", obj], cwd=path.parent)
        call([R.find("metallib"), obj, "-o", lib])
        try:
            text, rows, size = machine(folder, lib, name, target)
            forms.append(form("code", "Machine code", "machine_code", "text", "air-opt", f"xcrun metal-tt -arch {target} kernel.metallib pipeline.mtlp-json -o kernel.gpubin", text, "rebuilt",
                              f"{size} bytes from Apple's offline translator. macOS translates again when a program loads the kernel, and that code can differ."))
            links.append({"from": "source", "to": "code", "origin": "emitted", "pairs": [[[line, line], [at, at]] for at, f, line in rows if mine(f)]})
        except (Refused, R.Unavailable) as err:
            missing.append({"title": "Machine code", "why": f"metal-tt didn't make it: {str(err)[:300]}", "how": "Try another target, or see what `xcrun metal-tt` says.", "after": "air-opt"})
    last = forms[-1]["id"]
    missing += [{"title": "The GPU's instructions, as text", "after": last, "how": "None that Apple documents.",
                 "why": "Apple publishes neither the instruction set of its GPUs nor a disassembler: metal-objdump answers “no instruction printer for target agx3”. The bytes and their lines are above."},
                {"title": "The compiler's registers and spills", "after": last, "how": "Xcode's GPU debugger shows some of it for a captured program, in its window only.",
                 "why": "The machine code has sections named for statistics and remarks, but they are empty here and their format isn't documented."}]
    lines = len(source.splitlines())
    for link in links:
        link["pairs"] = [p for p in link["pairs"] if p[0][0] <= lines]
    return {"format": 1, "target": {"name": targets(".metal").get(target, target), "detail": f"{tool}, {' '.join(flags) or 'default flags'}"},
            "subject": {"file": str(path), "function": name, "digest": hashlib.sha256(source.encode()).hexdigest()}, "forms": forms, "steps": steps, "links": links, "missing": missing}


def kernel_file(module, define):
    """The file a function was written in, from the location on its first line."""
    m = re.search(r"!dbg (!\d+)", define)
    row = re.search(rf"^{re.escape(m[1])} = (.*)$", module, re.M) if m else None
    f = re.search(r"file: (!\d+)", row[1]) if row else None
    g = re.search(rf'^{re.escape(f[1])} = !DIFile\(filename: "([^"]*)"', module, re.M) if f else None
    return g[1] if g else None
