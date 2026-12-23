"""Every form clang takes a kernel through on its way to RISC-V, and each of its passes. The same flags as program.py's own compile, in separate runs."""
from __future__ import annotations

import re
import subprocess
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from .program import FLAGS, RISCV, tool

LOCATION = re.compile(r"<scratch space>:\d+:\d+|((?:/|<built-in>)[^:<>,]*):(\d+):\d+|\bline:(\d+):\d+")


def pairs(found) -> list:
    out = []
    for a, c in found:
        if out and out[-1][0][0] == a and out[-1][1][1] == c - 1:
            out[-1][1][1] = c
        else:
            out.append([[a, a], [c, c]])
    return out


def expanded(text, source) -> list:
    out, mine, at = [], False, 0
    for n, s in enumerate(text.splitlines(), 1):
        if m := re.match(r'# (\d+) "([^"]*)"', s):
            at, mine = int(m[1]), m[2] == source
        else:
            if mine and s.strip():
                out.append((at, n))
            at += 1
    return out


def tree(text, source) -> list:
    """clang prints a place only where it differs from the last one it printed."""
    out, file, line = [], None, None
    for n, s in enumerate(text.splitlines(), 1):
        first = None
        inside = s[s.find("<"):] if re.match(r"[ |`-]*\w+ 0x[0-9a-f]+ (?:parent 0x\w+ )?(?:prev 0x\w+ )?<", s) else ""
        depth, end = 0, 0
        for end, c in enumerate(inside):                                # the places are between the first < and its >
            depth += (c == "<") - (c == ">")
            if not depth:
                break
        for m in LOCATION.finditer(inside[:end + 1] + (re.match(r" (?:/\S+|line:\d+:\d+)", inside[end + 1:]) or [""])[0]):
            if m[1]:
                file, line = m[1], int(m[2])
            elif m[3]:
                line = int(m[3])
            first = first or (file, line)
        first = first or (file, line)
        if inside and first[0] == source and first[1]:
            out.append((first[1], n))
    return out


def debug(text, source) -> list:
    """By the locations LLVM keeps, followed out of anything inlined to the line of the kernel's own file."""
    nodes = {m[1]: m[2] for m in re.finditer(r"^\s*!(\d+) = (?:distinct )?(!DI\w+\(.*\))$", text, re.M)}

    def field(n, k):
        m = re.search(rf"\b{k}: (?:!(\d+)|(\d+))", nodes.get(n, ""))
        return m and (m[1] or m[2])

    def file(n):
        while n and "!DIFile" not in nodes.get(n, ""):
            n = field(n, "file") or field(n, "scope")
        m = re.search(r'filename: "([^"]*)", directory: "([^"]*)"', nodes.get(n or "", ""))
        return m and str(Path(m[2]) / m[1])

    def line(n):
        while n:
            if file(field(n, "scope")) == source:
                return int(field(n, "line") or 0)
            n = field(n, "inlinedAt")
        return 0
    seen, out = {}, []
    for n, s in enumerate(text.splitlines(), 1):
        if m := re.search(r"(?:!dbg|debug-location) !(\d+)", s):
            if m[1] not in seen:
                seen[m[1]] = line(m[1])
            if seen[m[1]]:
                out.append((seen[m[1]], n))
    return out


def assembly(text, source) -> list:
    files, now, out, base = {}, 0, [], Path()
    for n, s in enumerate(text.splitlines(), 1):
        if m := re.match(r'\s*\.file\s+(\d+) "([^"]*)"(?: "([^"]*)")?', s):
            base = Path(m[2]) if m[1] == "0" else base                  # the others may be relative to the first one's folder
            files[m[1]] = str(base / m[2] / (m[3] or ""))
        elif m := re.match(r"\s*\.loc\s+(\d+) (\d+)", s):
            now = int(m[2]) if files.get(m[1]) == source else 0
        elif re.match(r"\s*\.(section|cfi_endproc)", s):
            now = 0
        elif now and re.match(r"\s+[a-z]", s):
            out.append((now, n))
    return out


def passes(said) -> list:
    """[{name, changed, before, after, machine}] from -print-changed: the function's text whenever a pass changed it, a line when it didn't."""
    out, before = [], None
    parts = re.split(r"^\*\*\* IR (.*?) \*\*\*$", said, flags=re.M)
    for head, text in zip(parts[1::2], parts[2::2]):
        text = text.strip("\n")
        if head.startswith("Dump At Start"):
            before = text or before
            continue
        m = re.match(r"(?:Dump After|Pass) (.*?) on (?:loop .* in function )?(\S+?)( omitted because no change| filtered out| ignored)?$", head)
        if not m or m[3] in (" filtered out", " ignored"):
            continue
        name = m[1]
        machine = bool(re.search(r"\([\w-]+\)$", name))
        if m[3] or text == before:
            out.append({"name": name, "changed": False, "before": None, "after": None, "machine": machine})
        else:
            out.append({"name": name, "changed": True, "before": before, "after": text or None, "machine": machine})
            before = text or None
    return out


def forms(path, function, include) -> dict:
    clang, source = tool("clang++"), str(Path(path).resolve())
    base = [clang, *RISCV, *FLAGS, *(f"-I{p}" for p in include)]
    shown = lambda more: " ".join(["clang++", *base[1:], *more, source])       # noqa: E731

    def get(more, where="stdout"):
        got = subprocess.run([*base, *more, source], capture_output=True, text=True, timeout=120)
        if got.returncode:
            raise ValueError(f"clang could not write {' '.join(more)}:\n" + got.stderr[-600:])
        return getattr(got, where)
    want = {"expanded": ["-E"], "ast": ["-fsyntax-only", "-Xclang", "-ast-dump", "-Xclang", f"-ast-dump-filter={function}"],
            "ir-first": ["-S", "-emit-llvm", "-Xclang", "-disable-llvm-passes", "-o", "-"], "ir": ["-S", "-emit-llvm", "-o", "-"],
            "mir-first": ["-S", "-mllvm", "-stop-after=finalize-isel", "-o", "-"], "mir": ["-S", "-mllvm", "-stop-after=branch-relaxation", "-o", "-"], "assembly": ["-S", "-o", "-"]}
    changes = ["-c", "-o", "/dev/null", "-mllvm", "-print-changed", "-mllvm", f"-filter-print-funcs={function}"]
    with ThreadPoolExecutor(4) as pool:
        texts = dict(zip(want, pool.map(get, want.values())))
        ran = pool.submit(get, changes, "stderr").result()
        name = pool.submit(lambda: subprocess.run([clang, "--version"], capture_output=True, text=True).stdout.splitlines()[0]).result()
    about = [("expanded", "After the preprocessor", "expanded", "cpp", "source", "The kernel with every header and macro written out.", expanded),
             ("ast", "clang's syntax tree", "tree", "clang-ast", "expanded", f"Only {function}: the headers' own functions are left out by clang's filter.", tree),
             ("ir-first", "LLVM IR, before any pass", "ir", "llvm", "expanded", "What clang writes before LLVM's passes run.", debug),
             ("ir", "LLVM IR, optimised", "ir", "llvm", "ir-first", "After LLVM's middle passes, which know little about the hardware.", debug),
             ("mir-first", "Machine IR, instructions chosen", "machine_ir", "mir", "ir", "RISC-V instructions, still with as many registers as they like.", debug),
             ("mir", "Machine IR, registers given", "machine_ir", "mir", "mir-first", "After scheduling, register allocation and the last passes before it is written out.", debug),
             ("assembly", "Assembly", "assembly", "riscv", "mir", "As clang writes it, with its debugging notes.", assembly)]
    out, links = [], []
    for i, title, kind, language, made_from, note, places in about:
        out.append({"id": i, "title": title, "kind": kind, "language": language, "made_from": made_from, "tool": name, "command": shown(want[i]), "text": texts[i], "origin": "rebuilt", "note": note})
        count = len(Path(source).read_text().splitlines())
        links.append({"from": "source", "to": i, "origin": "rebuilt", "pairs": pairs([(a, c) for a, c in places(texts[i], source) if a <= count])})
    steps = [{"form": "mir" if p["machine"] else "ir", "seconds": None, **{k: p[k] for k in ("name", "changed", "before", "after")}} for p in passes(ran)]
    return {"forms": out, "steps": steps, "links": links, "missing": [
        {"title": "Vortex's own compiler's version", "why": "Vortex has a changed LLVM that adds split and join instructions around ifs. It is a large download and isn't installed; an ordinary clang made these.",
         "how": "Vortex's repository says how to get its toolchain (ci/toolchain_install.sh)."}]}
