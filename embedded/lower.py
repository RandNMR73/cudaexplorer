"""The forms a kernel takes on its way to a Raspberry Pi or a microcontroller, as a document in lower/FORMAT.md.

The compiler is the same Clang as the CPU explorer's, so its steps are read by the same code, cpu/lower.py. What differs is the
target: ELF instead of Mach-O, and Thumb or RISC-V. `python3 explorer.py lower FILE.c --on embedded --target pico` uses it.
"""
from __future__ import annotations

import concurrent.futures
import importlib.util
import re
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.append(str(HERE))
import emcore as e  # noqa: E402

core, Refused = e.core, e.Refused


def _cpu():
    """cpu/lower.py, by its file: this one has the same name."""
    key = "lower_provider_cpu"
    if key not in sys.modules:
        spec = importlib.util.spec_from_file_location(key, HERE.parent / "cpu/lower.py")
        mod = importlib.util.module_from_spec(spec)
        sys.modules[key] = mod
        try:
            spec.loader.exec_module(mod)
        except BaseException:
            del sys.modules[key]
            raise
    return sys.modules[key]


cpu = _cpu()
TITLE = "Raspberry Pi and microcontrollers"
SUFFIXES = ()                       # .c and .cpp are the CPU's unless --on embedded says otherwise
NAMED = (".c", ".cc", ".cpp", ".cxx")
OPTIONS = {"flags": "the compiler's flags; each board has its own usual ones", "function": "which function, in a file with several"}
FORMS = cpu.FORMS["clang"]


def ready():
    if (core.LLVM / "clang").exists():
        return True, ""
    return False, "It needs Homebrew's LLVM: brew install llvm. Apple's Clang can't build for these chips."


def targets(suffix):
    return {k: b["name"] for k, b in e.boards().items()}


def lower(path, target, options):
    path = Path(path)
    return compiled(path.read_text(encoding="utf-8"), target, options.get("flags"), "c" if path.suffix.lower() == ".c" else "c++", path.name, options.get("function"))


def compiled(source, board_id, flags=None, lang="c", name=None, function=None):
    """Every form of a kernel for one board, from the same compiler and flags as emcore.compile_kernel."""
    b = e.board(board_id)
    flags = b["build"]["opt"] if flags is None else flags
    try:
        p = e.plan(source, b, flags, lang, function)
    except e.callplan.Broken as err:
        raise Refused("\n".join(f"{name or 'kernel'}:{x['line']}:{x['col']}: {x['text']}" for x in err.problems)) from err
    symbol = p["symbol"]
    file = "kernel.cpp" if lang == "c++" else "kernel.c"
    base = e.command(b, lang, flags)
    program = "Clang " + (re.search(r"\d+\.\d+(\.\d+)?", core._version(base[0])) or [""])[0]
    typed = e.shown(b, flags)
    with tempfile.TemporaryDirectory(prefix="emb-") as tmp:
        Path(tmp, file).write_text(p["source"], encoding="utf-8")

        def call(args, limit=4_000_000):
            code, out, err = core._call(args, tmp, 60, limit)
            if code is None:
                raise Refused("The compiler took over 60 seconds, so it was stopped.")
            if code != 0:
                found = [f"{name or file}:{x['line']}:{x['col']}: {x['text']}" for x in core._problems(err) if x["level"] == "error"]
                raise Refused("\n".join(found) or (err.strip().splitlines() or ["The build failed."])[-1][:300])
            return out, err
        call([*base, "-c", file, "-o", "plain.o"])
        dumps = ["-fno-discard-value-names", "-mllvm", "-print-changed", "-mllvm", "-print-module-scope", "-mllvm", f"-filter-print-funcs={symbol}"]
        ast = ["-fsyntax-only", "-Xclang", "-ast-dump", "-Xclang", "-ast-dump-filter=" + p["function"], file]
        with concurrent.futures.ThreadPoolExecutor(2) as pool:
            build = pool.submit(call, [*base, "-w", "-g1", *dumps, "-S", file, "-o", "kernel.s"], 200_000_000)
            expand = pool.submit(call, [*base, "-w", "-E", file], 40_000_000)
            tree = pool.submit(call, [*base, "-w", *ast], 40_000_000)
            printed, expanded, tree = build.result()[1], expand.result()[0], tree.result()[0]
        call([base[0], base[1], *b["build"]["flags"], *(["-mno-relax"] if b["build"]["arch"] == "riscv32" else []), "-c", "kernel.s", "-o", "kernel.o"])
        for f in ("plain", "kernel"):                      # their code and constants alone, to compare
            call([str(core.LLVM / "llvm-objcopy"), "-O", "binary", "--only-section=.text*", "--only-section=.rodata*", "--only-section=.time_critical*", f + ".o", f + ".bin"])
        same = Path(tmp, "plain.bin").read_bytes() == Path(tmp, "kernel.bin").read_bytes()
        coded = cpu._disassembly(call([*e.disassembler(b), "-l", "kernel.o" if same else "plain.o"], 40_000_000)[0])
        most, origin = len(source.splitlines()), "emitted" if same else "rebuilt"
        forms, links, steps = [cpu._form("source", "source", lang, None, "", "", source, "emitted")], [], []

        def add(ident, kind, language, rows, how, came=origin, note="", by=program):
            forms.append(cpu._form(ident, kind, language, forms[-1]["id"], by, how, cpu._join(rows), came, note))
            links.append(cpu._links(ident, rows, most))
        add("preprocessed", "expanded", lang, cpu._preprocessed(expanded), f"{typed} -E {file}", "rebuilt", "Every #include and macro written out. The lines that only say where the text came from are left out.")
        add("ast", "tree", "clang-ast", cpu._syntax_tree(tree), " ".join([typed, *ast]), "rebuilt", f"Declarations with {p['function']} in their name. The addresses Clang prints are left out, since they differ each time.")
        cpu._llvm(printed, symbol, file, add, steps, " ".join([typed, "-g1", *dumps, "-S", file]))
        text = {f["id"]: cpu._bare(f["text"]).splitlines() for f in forms if f["id"] in ("ir-opt", "ir-target")}
        if len(text) == 2:
            links.append({"from": "ir-opt", "to": "ir-target", "origin": "matched", "pairs": cpu._alike(*text.values())})
        asm = assembly(Path(tmp, "kernel.s").read_text(), b["build"]["arch"])
        add("asm", "assembly", "asm", asm, f"{typed} -S {file}", note="Lines that only carry debug information are left out.")
        add("bytes", "machine_code", "objdump", coded, f"{typed} -c {file} && llvm-objdump -d kernel.o", "decoded",
            "The bytes the processor reads, before linking, so the addresses of other functions and data are still blank."
            + (" They are the same as in a build that wrote no steps." if same else " Asking for the steps changed the build, so the forms above belong to one that differs from these bytes."), "llvm-objdump")
        if same:
            links.append({"from": "asm", "to": "bytes", "origin": "matched", "pairs": cpu._one_to_one(asm, coded)})
    missing = [{"title": "The program in flash" if b["code"]["runs"] != "memory" else "The linked program", "after": "bytes", "how": "Build the whole project with the board's own tools, then llvm-objdump -d its .elf file.",
                "why": "A linker puts the function beside start-up code and libraries, and fills in the addresses. That needs your whole project."}]
    if "ir-target" not in text:
        missing.insert(0, {"title": "LLVM IR, ready for the target", "after": "ir-opt", "how": f"{typed} -mllvm -print-after-all -S {file} prints all of it.",
                           "why": f"The code generator changes the IR once more before it chooses instructions, and {program} doesn't report those passes one by one."})
    if b["kind"] == "cpu":
        missing.append({"title": "Micro-operations", "after": "bytes", "how": "For an estimate, see the timing in the embedded explorer.", "why": "The core may split an instruction into smaller operations of its own, and nothing here can show them."})
    return cpu._document(name or file, source, b["name"], " ".join([program + ",", *b["build"]["flags"], *flags.split()]), forms, steps, links, missing)


def assembly(text, arch):
    """The assembly without debug information, and each instruction's source line."""
    rows, line, files, skip, mark = [], None, {}, False, e.COMMENT[arch]
    for raw in text.splitlines():
        bare = raw.strip()
        if re.match(r"\.(section|text|data|bss)\b", bare):
            skip = ".debug_" in bare or ".note" in bare or ".ARM.ex" in bare
        if skip or not bare or re.match(r"\.(cfi_|addrsig|ident|fnstart|fnend|cantunwind|save|pad|setfp|eabi_attribute|attribute|option)", bare):
            continue
        m = re.match(r'\.file\s+(\d+)\s+(?:"[^"]*"\s+)?"([^"]*)"', bare)
        if m:
            files[m[1]] = m[2]
            continue
        m = re.match(r"\.loc\s+(\d+)\s+(\d+)", bare)
        if m:
            line = int(m[2]) or None if re.search(cpu.MINE, files.get(m[1], "kernel.c")) else None
            continue
        if re.match(r"\.globl|\.type", bare):
            line = None
        code = raw[:1] in (" ", "\t") and not bare.startswith((".", mark))
        rows.append((raw.rstrip(), line if code else None))
    used = set(re.findall(r"\.L[\w$]+", "\n".join(t for t, _ in rows if not re.match(r"\.L[\w$]+:", t))))
    return [r for r in rows if not (re.match(r"\.L[\w$]+:", r[0]) and r[0].split(":")[0] not in used)]
