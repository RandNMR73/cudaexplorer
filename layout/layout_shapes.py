"""Structs as they lie in memory: fields, holes, cache lines, a better order and what stands against it. Read from debug information; nothing runs.

    shapes(PATHS, flags) -> {"structs": [...], ...}

Offsets and sizes are the compiler's own (`translated`: read from what it built). The better order and its size follow from the alignment rules of the C ABI, and
`tests/test_layout.py` holds them against what clang lays out when the order is really changed.
"""
from __future__ import annotations

import re
import shutil
import subprocess
import tempfile
from pathlib import Path

import layout_dwarf as dwarf

LINE = 128 if Path("/usr/sbin/sysctl").exists() and subprocess.run(["/usr/sbin/sysctl", "-n", "hw.cachelinesize"], capture_output=True, text=True).stdout.strip() == "128" else 64
C, CPP, RUST, SWIFT = (".c", ".m"), (".cc", ".cpp", ".cxx", ".mm"), (".rs",), (".swift",)
SOURCES = (*C, *CPP, *RUST, *SWIFT)
NOT_OURS = re.compile(r"/(usr|opt|nix)/|/Xcode[^/]*\.app/|/CommandLineTools/|/rustlib/|/\.cargo/|\.swiftinterface$|^/rustc/|<")


class Refused(ValueError):
    """What was asked can't be done, in words for a person."""


def up(x, to):
    return -(-x // to) * to


def sh(cmd, cwd=None, timeout=120, env=None):
    try:
        r = subprocess.run([str(x) for x in cmd], cwd=cwd, capture_output=True, text=True, errors="replace", timeout=timeout, env=env)
    except FileNotFoundError:
        raise Refused(f"{cmd[0]} isn't installed here.") from None
    except subprocess.TimeoutExpired:
        raise Refused(f"{cmd[0]} didn't finish in {timeout} seconds.") from None
    return r


def build_for_shapes(paths, flags, tmp):
    """Objects with debug information of everything, also of types nobody uses."""
    out = []
    for i, p in enumerate(paths):
        p, ext, o = Path(p), Path(p).suffix, Path(tmp) / f"{i}.o"
        if ext in (*C, *CPP):
            cmd = ["clang" if ext in C else "clang++", *([] if ext in C or any(f.startswith("-std") for f in flags) else ["-std=c++20"]), "-w", "-g", "-fstandalone-debug", "-fno-eliminate-unused-debug-types", *flags, "-c", p, "-o", o]
        elif ext in RUST:
            cmd = ["rustc", "-g", "--edition", "2021", "-Awarnings", "--emit=obj", *flags, "-o", o, p]
        else:
            cmd = ["swiftc", "-g", "-gdwarf-types", "-suppress-warnings", *flags, "-c", p, "-o", o]
        r = sh(cmd, p.parent)
        if r.returncode:
            said = next((x for x in r.stderr.splitlines() if "error" in x), r.stderr.strip()[:300] or "no reason given")
            raise Refused(f"{p.name} doesn't build: {said.replace(str(p), p.name)}")
        out.append(o)
    return out


# ---------------------------------------------------------------- one struct

def fields(info, die):
    """[{name, type, at, bytes, align, bits, fixed, volatile, atomic, kind}] in the order of their places."""
    out, swift = [], info.language(die) == "Swift"
    end = 0
    for k in die.kids:
        if k.tag not in ("member", "inheritance") or k.a.get("external") or k.a.get("declaration"):
            continue
        t, at = info.of(k), k.a.get("data_member_location")
        size, align = info.size(t), max(info.align(t), k.a.get("alignment") or 0)
        bits = k.a.get("bit_size")
        if bits is not None:
            start = k.a.get("data_bit_offset", (at or 0) * 8)
            out.append({"name": k.name or "(nameless)", "type": info.said(t), "at": start // 8, "bytes": (start + bits - 1) // 8 - start // 8 + 1 if bits else 0, "align": align, "bits": [start, bits], "fixed": False, "kind": "bits"})
            continue
        if at is None:
            if die.tag != "union_type":
                continue
            at = 0
        if swift:                                           # Swift writes where the field before it ends, not where this one begins
            at = up(max(at, end), align)
            end = at + size
        bare = info.bare(t)
        base = k.tag == "inheritance"
        out.append({"name": info.said(t) if base else k.name or "(nameless)", "type": info.said(t), "at": at, "bytes": size, "align": align, "bits": None, "fixed": base or bool(k.name and k.name.startswith("_vptr")),
                    "kind": "base" if base else "table of virtual functions" if k.name and k.name.startswith("_vptr") else "struct" if bare is not None and bare.tag in dwarf.STRUCTS else "array" if bare is not None and bare.tag == "array_type" else "plain",
                    "volatile": info.volatile(t), "atomic": info.atomic(t), "flexible": bare is not None and bare.tag == "array_type" and size == 0})
    return sorted(out, key=lambda f: (f["bits"][0] if f["bits"] else f["at"] * 8, f["bytes"]))


def leaves(info, die, at=0, name="", deep=0):
    """Every plain field with its place, nested structs opened: pos.x. An array stays one field unless it is of structs."""
    out = []
    swift = info.language(die) == "Swift"
    for i, f in enumerate(fields(info, die)):
        if swift and f["name"] == "(nameless)":             # a tuple's parts are called by their number
            f = {**f, "name": str(i)}
        member = next((k for k in die.kids if (k.name == f["name"] or k.tag == "inheritance" and f["kind"] == "base") and k.tag in ("member", "inheritance") and not k.a.get("external")), None)
        t = info.bare(info.of(member)) if member is not None else None
        said = name + ("" if f["kind"] == "base" else f["name"])
        if t is not None and t.tag in dwarf.STRUCTS and t.tag != "union_type" and f["bytes"] and deep < 4 and info.size(t) == f["bytes"]:
            inner = leaves(info, t, at + f["at"], said + "." if f["kind"] != "base" else name, deep + 1)
            if len(inner) == 1 and f["kind"] != "base" and inner[0]["name"][len(said) + 1:][:1] in ("_", ""):
                inner = []                                  # Swift's Double and std::atomic are structs of one value, with a name of the library's own
            if inner:
                out += inner
                continue
        out.append({"name": said, "type": f["type"], "at": at + f["at"], "bytes": f["bytes"], "bits": f["bits"]})
    return out


def holes(flds, size):
    """[{at, bytes}] nobody uses, the one at the end last."""
    out, end = [], 0
    for f in flds:
        if f["at"] > end:
            out.append({"at": end, "bytes": f["at"] - end, "end": False})
        end = max(end, f["at"] + f["bytes"])
    if size > end and not any(f.get("flexible") for f in flds):
        out.append({"at": end, "bytes": size - end, "end": True})
    return out


def units(flds):
    """What can be moved: neighbouring bit fields go together."""
    out = []
    for f in flds:
        if f["bits"] and out and out[-1]["bits"] and f["align"] == out[-1]["align"]:
            u = out[-1]
            u["fields"].append(f["name"])
            u["bits"] += f["bits"][1]
            u["bytes"] = up(-(-u["bits"] // 8), 1)
        else:
            out.append({"fields": [f["name"]], "bytes": -(-f["bits"][1] // 8) if f["bits"] else f["bytes"], "align": f["align"], "bits": f["bits"][1] if f["bits"] else 0, "fixed": f["fixed"], "flexible": f.get("flexible", False)})
    return out


def place(order, start=0, least=1):
    """Lays units out by the ABI's rule: each at the next multiple of its alignment. ({field: offset}, size)"""
    at, end, most = {}, start, least
    for u in order:
        most = max(most, u["align"])
        end = up(end, u["align"])
        for name in u["fields"]:
            at[name] = end
        end += u["bytes"]
    return at, max(up(end, most), 1)


def better(flds, size, align, use=None):
    """The order that takes the fewest bytes, and of those the one nearest to the present one. With `use` ({field: accesses}), the used fields come first when that costs no bytes.
    None when nothing can be moved or gained."""
    fixed = [u for u in units(flds) if u["fixed"]]
    last = [u for u in units(flds) if u["flexible"]]
    free = [u for u in units(flds) if not u["fixed"] and not u["flexible"]]
    if len(free) < 2:
        return None
    start = min((f["at"] for f in flds if not f["fixed"] and f["bytes"]), default=0) if fixed else 0
    hot = (lambda u: sum(use.get(n, 0) for n in u["fields"])) if use else (lambda u: 0)
    tries = [sorted(free, key=lambda u: -u["align"])]
    if use:
        a, b = [u for u in free if hot(u)], [u for u in free if not hot(u)]
        tries = [sorted(a, key=lambda u: -u["align"]) + sorted(b, key=lambda u: u["align"]), sorted(a, key=lambda u: -u["align"]) + sorted(b, key=lambda u: -u["align"]), sorted(free, key=lambda u: (-u["align"], not hot(u)))]
    best = None
    for t in tries:
        at, n = place(t + last, start, align)
        span = max((at[x] + u["bytes"] for u in t if hot(u) for x in u["fields"]), default=0) if use else 0
        moved = sum(1 for x, y in zip([n_ for u in free for n_ in u["fields"]], [n_ for u in t for n_ in u["fields"]]) if x != y)
        if best is None or (n, span, moved) < best[0]:
            best = ((n, span, moved), t)
    (n, span, _), t = best
    before = max((f["at"] + f["bytes"] for f in flds if use and use.get(f["name"], 0)), default=0)
    if n > size or n == size and not (use and span < before and -(-span // LINE) < -(-before // LINE)):
        return None
    at, n = place(t + last, start, align)
    return {"order": [f["name"] for f in flds if f["fixed"]] + [x for u in t + last for x in u["fields"]], "at": {**{f["name"]: f["at"] for f in flds if f["fixed"]}, **at}, "bytes": n, "saves": size - n}


# ---------------------------------------------------------------- what stands against a change

IO = r"\b(f?write|f?read|pwrite|pread|send|recv|sendto|recvfrom|sendmsg|mmap|ioctl|msgsnd|shm_open|write_all|read_exact)\b"
DEVICE = r"\b(newBufferWith\w+|setBytes|makeBuffer|clEnqueue\w+|clSetKernelArg|cuda(Host)?Mem\w*|cuMem\w+|hipMem\w+|glBufferData|glBufferSubData|vkMapMemory|vkCmd\w+|memoryBarrier)\b"


def bodies(text, name, line=None):
    """(what stands before the braces, the text in them) of `struct NAME { }`, or of the struct at a line."""
    spots = [m.start() for m in re.finditer(rf"\b(?:struct|class)\b[^;{{}}()]*\b{re.escape(name)}\b[^;{{}}()]*(?=\{{)", text)] or [m.start() for m in re.finditer(r"\bstruct\b[^;{}()]*(?=\{)", text)]
    lines = [0, *(m.end() for m in re.finditer("\n", text))]
    if line and len(spots) > 1:
        goal = lines[min(line, len(lines)) - 1]
        spots.sort(key=lambda s: abs(s - goal))
    for s in spots[:1]:
        i = text.index("{", s)
        depth, j = 0, i
        while j < len(text):
            depth += {"{": 1, "}": -1}.get(text[j], 0)
            j += 1
            if not depth:
                break
        before = text[max(text.rfind(";", 0, s), text.rfind("}", 0, s)) + 1:s]
        return before + text[s:i], text[i:j], text[j:text.find(";", j) + 1 or j]
    return "", "", ""


def bare_text(text):
    """Comments and what is in quotes blanked out, line for line."""
    keep = lambda m: re.sub(r"[^\n]", " ", m[0]) if m[0][0] == "/" else m[0][0] + " " * (len(m[0]) - 2) + m[0][-1]  # noqa: E731
    return re.sub(r'/\*.*?\*/|//[^\n]*|"(?:\\.|[^"\\\n])*"', keep, text, flags=re.S)


def against(name, die, info, flds, texts, ours):
    """[{"stops": True or False, "why", "line", "file"}]. `stops`: somebody outside this code may rely on the order. Otherwise it is something to change along with it.
    An empty list means that nothing was found, not that there is nothing."""
    out, language = [], info.language(die)

    def say(stops, why, file=None, line=None):
        if not any(x["why"] == why for x in out):
            out.append({"stops": stops, "why": why, "file": file and Path(file).name, "line": line})
    where = die.a.get("decl_file")
    if where and where not in ours and (NOT_OURS.search(where) or not any(Path(where).is_relative_to(Path(o).parent) for o in ours)):
        say(True, f"It is declared in {Path(where).name}, outside this program: other libraries are built against its order.")
    if any(f["at"] % f["align"] for f in flds if f["bytes"] and not f["bits"]) or die.a.get("alignment") == 1:
        say(True, "It is packed, so its order is somebody's format: a file, a message or a device.")
    if any(f.get("volatile") and not f.get("atomic") for f in flds) and language != "Rust":
        say(True, "It has volatile fields, as the registers of a device have.")
    if die.tag == "union_type":
        say(True, "It is a union: all its fields begin at the same place.")
    word = re.escape(name.split("<")[0].split("::")[-1])
    for file, raw in texts.items():
        text = bare_text(raw)
        at = lambda m: text.count("\n", 0, m.start()) + 1  # noqa: E731
        head, body, tail = bodies(text, name.split("<")[0], die.a.get("decl_line") if where == file else None)
        if language == "Rust":
            if re.search(rf"repr\s*\([^)]*\b(C|packed|transparent)\b[^)]*\)[^{{;]*\bstruct\s+{word}\b", text):
                say(True, "It is repr(C): the order was fixed on purpose, usually because C code, a file or a device reads it.", file)
            continue
        if language == "Swift":
            if re.search(rf"@frozen[^{{]*struct\s+{word}\b", text):
                say(True, "It is @frozen: programs built against this library rely on its order.", file)
        if where in (None, file) and re.search(r"\bpacked\b|scalar_storage_order", head + tail):
            say(True, "It is packed, so its order is somebody's format: a file, a message or a device.", file)
        inside = [m for m in re.finditer(r'extern\s+"[^"]*"\s*\{', text) if where == file and body and m.start() < text.find(body) and text[m.start():text.find(body)].count("{") > text[m.start():text.find(body)].count("}")]
        if inside:
            say(True, 'It is declared in an extern "C" block, so code in another language may rely on its order.', file, at(inside[0]))
        held = {m[1] for m in re.finditer(rf"\b{word}\b(?:\s*<[^<>]*>)?(?:\s+const|\s*[*&])*\s*\b([A-Za-z_]\w*)\b(?!\s*\()", text)} | {m[1] for m in re.finditer(rf"\b([A-Za-z_]\w*)\s*:\s*\[?{word}\b", text)}
        whole = rf"(sizeof\s*\(?\s*(struct\s+)?(\*?\s*)?({word}|{'|'.join(map(re.escape, sorted(held))) or word})\b|MemoryLayout\s*<\s*{word}\s*>|\b(vector|array|span)\s*<\s*{word}\s*>)"
        for m in re.finditer(r"[^;{}]*[;{}]", text):
            s = m[0]
            if not re.search(whole, s):
                continue
            line = text.count("\n", 0, m.start() + len(s) - len(s.lstrip())) + 1
            if re.search(DEVICE, s):
                say(True, "It is copied to a device as it is: the code there must have the same order.", file, line)
            elif re.search(IO, s):
                say(True, "It is written to or read from a file or another process as it is: the order is the format.", file, line)
            elif re.search(r"\b(static_assert|_Static_assert)\b", s):
                say(True, "The source checks its size, so somebody relies on it.", file, line)
            elif re.search(r"\bmemcmp\b|\bhash\w*\s*\(", s):
                say(False, "Its bytes are compared or hashed as a whole.", file, line)
        for m in re.finditer(rf"\boffsetof\s*\(\s*(struct\s+)?{word}\b", text):
            say(True, "The source uses offsetof on it, so somebody relies on its order.", file, at(m))
        for m in re.finditer(rf"(?:\b{word}\b\s*\w*\s*(?:\[[^\]]*\]\s*)*=\s*\{{\s*\{{?|\(\s*(?:struct\s+)?{word}\s*\)\s*\{{|\b{word}\s*\{{)\s*(?!0\s*\}})(?=[^\s.}}{{])", text):
            if language in ("C", "C++") and not re.search(r"\b(struct|class|enum|union|namespace)\s+$", text[max(0, m.start() - 12):m.start()]) and text[max(0, m.start() - 1)] != ">":
                say(False, "It is filled in by order, { a, b, … }: name the fields there, .a = …, before you change the order.", file, at(m))
        first = next((f for f in flds if f["bytes"]), None)
        if first and first["kind"] == "struct" and re.search(rf"\(\s*(const\s+)?(struct\s+)?{re.escape(first['type'])}\s*\*\s*\)", text):
            say(True, f"Its pointer is also used as a pointer to its first field, {first['name']}, which must stay first.", file)
    if where and Path(where).suffix in (".h", ".hpp", ".hh", ".inc") and not any(x["stops"] for x in out):
        say(False, f"It is declared in {Path(where).name}: every program that includes it must be built again.")
    return out


# ---------------------------------------------------------------- all structs of a program

def shape(info, die, texts, ours, use=None):
    flds, size = fields(info, die), info.size(die)
    if not flds or not size:
        return None
    language = info.language(die)
    gaps = holes(flds, size)
    line = die.a.get("decl_line")
    where = die.a.get("decl_file")
    if not where:                                           # rustc doesn't say where a type is
        for f, t in texts.items():
            m = re.search(rf"\b(struct|enum)\s+{re.escape((die.name or '').split('<')[0])}\b", t)
            if m:
                where, line = f, t.count("\n", 0, m.start()) + 1
                break
    stands = against(die.name or info.typedefs.get(die.at) or "", die, info, flds, texts, ours)
    other = better(flds, size, info.align(die), use) if die.tag != "union_type" else None
    if other and language == "Rust" and not any(x["stops"] for x in stands):
        other = None                                        # rustc has chosen the order already
    # how elements of an array lie on lines, when the first begins a line
    n = LINE // _gcd(size, LINE)
    over = sum((i * size) // LINE != (i * size + size - 1) // LINE for i in range(n)) / n if size <= LINE else None
    return {"name": info.path_of(die), "language": language, "kind": die.tag.replace("_type", "").replace("structure", "struct"), "file": where, "line": line, "bytes": size, "align": info.align(die),
            "fields": [{k: v for k, v in f.items() if k not in ("fixed",)} | {"lines": [f["at"] // LINE, (f["at"] + max(f["bytes"], 1) - 1) // LINE]} for f in flds],
            "holes": gaps, "lost": sum(g["bytes"] for g in gaps), "lines": up(size, LINE) // LINE, "split": over, "better": other,
            "against": stands, "changeable": not any(x["stops"] for x in stands),
            "note": "rustc orders the fields itself, so the order in the source doesn't matter." if language == "Rust" and not any(x["stops"] for x in stands) else None}


def _gcd(a, b):
    while b:
        a, b = b, a % b
    return a


def every(info, texts, ours, only=None, use=None):
    """The program's own structs, those that waste most first; how many of libraries were left out."""
    seen, out, others = set(), [], 0
    for d in info.every:
        if d.tag not in dwarf.STRUCTS or d.a.get("declaration") or not (d.name or d.at in info.typedefs) or not info.size(d):
            continue
        where = d.a.get("decl_file")
        named = info.path_of(d)
        own = where in ours or where and not NOT_OURS.search(where) or not where and any(re.search(rf"\b(struct|enum)\s+{re.escape((d.name or '?').split('<')[0])}\b", t) for t in texts.values())
        if only:
            if only not in (named, d.name, info.typedefs.get(d.at)):
                continue
        elif not own or "{" in named or "lambda" in named:
            others += 1
            continue
        key = (named, info.size(d))
        if key in seen:
            continue
        seen.add(key)
        got = shape(info, d, texts, ours, use)
        if got:
            out.append(got)
    out.sort(key=lambda s: (-(s["better"] or {}).get("saves", 0) * s["changeable"], -s["lost"], s["name"]))
    return out, others


def read_texts(paths, info=None):
    """{path: text} of the sources and of the project's own headers that the debug information names."""
    names = {str(Path(p).resolve()) for p in paths}
    if info:
        names |= {f for d in info.every if (f := d.a.get("decl_file")) and not NOT_OURS.search(f)}
    out = {}
    for n in names:
        try:
            if Path(n).suffix and Path(n).stat().st_size < 2 << 20:
                out[n] = Path(n).read_text(errors="replace")
        except OSError:
            pass
    return out


def shapes(paths, flags=(), only=None):
    """The structs of source files, or of one built program or object file."""
    paths = [str(Path(p).resolve()) for p in paths]
    for p in paths:
        if not Path(p).exists():
            raise Refused(f"There is no file {Path(p).name}.")
    src = [p for p in paths if Path(p).suffix in SOURCES]
    if src and len(src) != len(paths):
        raise Refused("Give source files, or one built program, not both.")
    out, others = [], 0
    with tempfile.TemporaryDirectory(prefix="layout-") as tmp:
        try:
            objects = build_for_shapes(src, list(flags), tmp) if src else [_symbols(p) for p in paths]
            for o in objects:
                info = dwarf.read(o)
                texts = read_texts(src, info)
                got, n = every(info, texts, set(src), only)
                have = {(s["name"], s["bytes"]) for s in out}
                out += [s for s in got if (s["name"], s["bytes"]) not in have]
                others += n
        except dwarf.Unreadable as e:
            raise Refused(str(e)) from None
    if only and not out:
        raise Refused(f"There is no struct {only} in {', '.join(Path(p).name for p in paths)}.")
    return {"kind": "layout", "source": "translated", "line_bytes": LINE, "files": [Path(p).name for p in paths], "structs": out, "left_out": others,
            "notes": ["Offsets and sizes are read from what the compiler built. A better order follows from the alignment rules; nothing ran, so whether it makes the program faster isn't known: that takes `data`.",
                      "Which line a field is on is drawn for a struct that begins a cache line. malloc gives multiples of 16 bytes, so in a run it may begin elsewhere.",
                      "What stands against a change is searched for in these files only. Not finding anything is not proof."]}


def _symbols(path):
    """A program's debug information: beside it in a .dSYM on a Mac."""
    p = Path(path)
    beside = Path(str(p) + ".dSYM") / "Contents/Resources/DWARF" / p.name
    if beside.exists():
        return beside
    if shutil.which("dsymutil") and p.suffix != ".o" and p.is_file() and p.read_bytes()[:4] == b"\xcf\xfa\xed\xfe":
        raise Refused(f"{p.name} keeps its debug information elsewhere. Run: dsymutil {p.name}")
    return p
