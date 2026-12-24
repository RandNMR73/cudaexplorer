"""Any AMD GPU code object, whatever made it: its kernels, instructions, source lines and arguments, read from the file itself.

HIP, OpenCL, C++, Rust, MLIR, Triton, PyTorch and the rest all end in the same thing, an ELF file for the GPU. This starts there and needs
no source. Lines, and the names and types of arguments, come from the debug information (DWARF) that the compiler left, if it did.

`read` takes a code object (.hsaco, .co, .so or an unlinked .o) or a program or library that has some inside. `make` builds one from a
source file, for the languages that a compiler on this computer can build for an AMD GPU.
"""
from __future__ import annotations

import functools
import json
import os
import re
import shutil
import struct
import subprocess
import tempfile
from pathlib import Path

import amdcore

core, Refused, TRIPLE = amdcore.core, amdcore.Refused, amdcore.TRIPLE
AMDGPU = 224                                        # e_machine of an ELF file for an AMD GPU
MOST = 400_000_000                                  # bytes of a file that is searched
PLAIN, PACKED, TABLE = b"__CLANG_OFFLOAD_BUNDLE__", b"CCOB", b"\x10\xff\x10\xad"       # how Clang puts code objects into a program
LIBRARY = re.compile(r"/rustlib/|^/rustc/|/lib/clang/|/opt/rocm|/llvm-project/|/amd/include/gpu\.h$|/compiler-builtins|/include/c\+\+/")
OBJECTS = (".hsaco", ".co", ".o", ".so", ".out", ".exe", ".dylib", ".bin", "")
SOURCES = {".rs": "Rust", ".mlir": "MLIR", ".ll": "LLVM IR", ".cpp": "C++", ".cc": "C++", ".cxx": "C++", ".c": "C", ".s": "AMD assembly"}


# ---------------------------------------------------------------- finding the code objects in a file

def is_ours(data):
    return data[:4] == b"\x7fELF" and data[4:6] == b"\x02\x01" and struct.unpack_from("<H", data, 18)[0] == AMDGPU


def _spots(data, magic):
    at = data.find(magic)
    while at >= 0:
        yield at
        at = data.find(magic, at + 1)


def _bundle(data):
    """The AMD code objects in one of Clang's bundles: a count, then for each its place, size and target."""
    out, (count,) = [], struct.unpack_from("<Q", data, len(PLAIN))
    at = len(PLAIN) + 8
    for _ in range(count if count < 1000 else 0):
        start, size, name = struct.unpack_from("<QQQ", data, at)
        at += 24 + name
        if is_ours(data[start:start + size]):
            out.append(data[start:start + size])
    return out


def _unpack(tmp, blob):
    """A compressed bundle, opened by Clang's own tool."""
    Path(tmp, "packed").write_bytes(blob)
    tool, out = str(core.LLVM / "clang-offload-bundler"), []
    said = subprocess.run([tool, "--list", "--type=o", "--input=packed"], cwd=tmp, capture_output=True, text=True, timeout=60)
    for name in [x for x in said.stdout.split() if "amdgcn" in x or "amdgpu" in x]:
        if subprocess.run([tool, "--unbundle", "--type=o", "--input=packed", "--output=one", f"--targets={name}"], cwd=tmp, capture_output=True, timeout=60).returncode == 0:
            one = Path(tmp, "one").read_bytes()
            if is_ours(one):
                out.append(one)
    return out


def _table(blob):
    """The other container, which OpenMP and Clang's newer driver use: entries of a kind, a place and a size."""
    out = []
    _, version, _, entry, count = struct.unpack_from("<4sIQQQ", blob)
    count = count if version > 1 else 1                  # version 1 has one entry, and its size here
    for i in range(count if count < 1000 else 0):
        start, size = struct.unpack_from("<QQ", blob, entry + 40 * i + 24) if entry + 40 * i + 40 <= len(blob) else (0, 0)
        if is_ours(blob[start:start + size]):
            out.append(blob[start:start + size])
    return out


def inside(path):
    """Every AMD code object in a file, as bytes."""
    path = Path(path)
    if path.stat().st_size > MOST:
        raise Refused(f"{path.name} is over {MOST // 1_000_000} MB.")
    data = path.read_bytes()
    if is_ours(data):
        return [data]
    out = []
    with tempfile.TemporaryDirectory(prefix="amdx-") as tmp:
        for magic, get in ((PLAIN, _bundle), (TABLE, _table), (PACKED, functools.partial(_unpack, tmp))):
            for at in _spots(data, magic):
                size = len(data) - at
                try:
                    if magic == PACKED:
                        version = struct.unpack_from("<H", data, at + 4)[0]
                        size = struct.unpack_from("<I", data, at + 8)[0] if version == 2 else struct.unpack_from("<Q", data, at + 8)[0] if version == 3 else size
                    out += get(data[at:at + size])
                except (struct.error, subprocess.TimeoutExpired):
                    continue                             # the same letters by chance
    return list(dict.fromkeys(out))


# ---------------------------------------------------------------- one code object

def target(note):
    """The chip a code object is for, such as gfx942."""
    m = re.search(r"amdhsa\.target:\s*'?\S*?(gfx[\w-]+)", note)
    return m[1] if m else None


def _run(args, feed=None, cwd=None):
    done = subprocess.run([str(core.LLVM / args[0]), *map(str, args[1:])], input=feed, cwd=cwd, capture_output=True, text=True, errors="replace", timeout=120)
    if done.returncode:
        raise Refused(f"{args[0]} failed: " + (done.stderr.strip().splitlines() or ["no reason given"])[-1][:300])
    return done.stdout


def short(names):
    """{name in the object: the name a person wrote}"""
    names = list(names)
    said = _run(["llvm-cxxfilt"], "\n".join(names)).splitlines() if names else []
    return {n: re.sub(r"\(.*|<.*", "", s).split("::")[-1].split(" ")[-1] or n for n, s in zip(names, said)}


def frame(frames):
    """(file, line): the nearest place outside a compiler's own library. Inlined functions come first, their callers after."""
    for f in frames:
        if f.get("FileName") and not LIBRARY.search(f["FileName"]):
            return f["FileName"], f.get("Line") or None
    return None, None


def told(text):
    """{function: [(type, name)]} of the arguments, from llvm-dwarfdump. The same in every language."""
    out, stack = {}, []
    for part in re.split(r"\n(?=0x[0-9a-f]+: )", text):
        m = re.match(r"0x[0-9a-f]+:(\s+)DW_TAG_(\w+)", part)
        if not m:
            continue
        depth, tag = len(m[1]), m[2]
        while stack and stack[-1][0] >= depth:
            stack.pop()
        name, link = (re.search(rf'DW_AT_{k}\s*\("([^"]*)"\)', part) for k in ("name", "linkage_name"))
        if tag == "subprogram":
            args = []
            stack.append((depth, args))
            for x in (name, link):
                if x and "DW_AT_declaration" not in part:
                    out[x[1]] = args
        elif tag == "formal_parameter" and stack and stack[-1][0] == depth - 2 and stack[-1][1] is not None:
            kind = re.search(r'DW_AT_type\s*\(0x[0-9a-f]+ "([^"]*)"\)', part)
            stack[-1][1].append((kind[1].strip() if kind else "", name[1] if name else ""))
        else:
            stack.append((depth, None))
    return {k: v for k, v in out.items() if v}


def rows(so, chip):
    """The listing amdcore makes from a compiler's assembly, made from the finished file: rows with address, bytes, file and line."""
    out, functions = [], []
    for raw in _run(["llvm-objdump", "-d", so]).splitlines():
        m = re.match(r"^([0-9a-f]+) <([^>]+)>:$", raw)
        if m:
            functions.append({"name": m[2], "id": m[2], "start": len(out)})
            continue
        m = re.match(r"^\s+(\S+)\s*(.*?)\s*// ([0-9A-F]+): ((?:[0-9A-F]{8} ?)+)(.*)$", raw)
        if m and functions and m[1] != "s_code_end":
            out.append({"text": m[1] + ("\t" + m[2] if m[2] else ""), "op": m[1], "kind": amdcore.kind(m[1]), "vec": None, "flag": None, "address": int(m[3], 16), "bytes": m[4].strip(),
                        "file": None, "line": None})
    for i, f in enumerate(functions):
        f["end"] = functions[i + 1]["start"] if i + 1 < len(functions) else len(out)
        mine = out[f["start"]:f["end"]]
        f["bytes"] = mine[-1]["address"] + 4 * len(mine[-1]["bytes"].split()) - mine[0]["address"] if mine else 0
    said = _run(["llvm-symbolizer", f"--obj={so}", "--output-style=JSON"], "".join(f"{r['address']:#x}\n" for r in out)) if out else ""
    for r, line in zip(out, said.splitlines()):
        r["file"], r["line"] = frame(json.loads(line).get("Symbol", ()))
    amdcore.waits(out, chip if chip in amdcore.CHIPS else "gfx942")
    return out, [f for f in functions if f["end"] > f["start"]]


def read(path, chip=None, link=None):
    """{chip, chips, elf, note, meta, built, names}: one code object of a file, linked, with everything that can be read from it. `chip` picks
    one when the file has several, and `link` more files to link with an unlinked one."""
    path, found = Path(path), {}
    if not (core.LLVM / "llvm-readobj").exists():
        raise Refused("This needs " + (amdcore.status()["missing"] or ["Homebrew's llvm"])[0] + ".")
    for elf in inside(path):
        absent = []
        with tempfile.TemporaryDirectory(prefix="amdx-") as tmp:
            one = Path(tmp, "one.o")
            one.write_bytes(elf)
            if struct.unpack_from("<H", elf, 16)[0] == 1:                    # unlinked: its addresses are still empty
                import amdemu
                if not amdemu.linker():
                    raise Refused("Linking this needs ld.lld (it comes with Rust, or brew install lld).")
                how = [amdemu.linker(), "-shared", "--gc-sections", "--error-limit=0", "one.o", *map(str, link or ()), "-o", "one.so"]
                done = subprocess.run(how, cwd=tmp, capture_output=True, text=True, timeout=60)
                absent = sorted(set(re.findall(r"undefined \w*\s*symbol: (.+)", done.stderr)))
                if absent:                               # it can still be read, only not run
                    done = subprocess.run([*how, "--noinhibit-exec"], cwd=tmp, capture_output=True, text=True, timeout=60)
                if done.returncode:
                    raise Refused("It didn't link: " + (done.stderr.strip().splitlines() or ["no reason given"])[-1][:300])
                one = Path(tmp, "one.so")
            note = _run(["llvm-readobj", "--notes", one])
            meta = amdcore.metadata(note)
            if meta:
                found.setdefault(target(note), []).append((one.read_bytes(), note, meta, absent))
    if not found:
        raise Refused(f"There is no AMD GPU kernel in {path.name}.")
    use = chip if chip else next((c for c in found if c in amdcore.CHIPS), next(iter(found)))
    if use not in found:
        raise Refused(f"{path.name} is built for {', '.join(map(str, found))}, not {use}.")
    parts = []
    for elf, note, meta, absent in found[use]:
        with tempfile.TemporaryDirectory(prefix="amdx-") as tmp:
            so = Path(tmp, "one.so")
            so.write_bytes(elf)
            listed, functions = rows(so, use)
            types, names = told(_run(["llvm-dwarfdump", "--debug-info", so])), short(meta)
            missing = sorted({*absent, *amdcore.undefined(_run(["llvm-nm", "-D", "-u", so]))})
        for k, m in meta.items():
            seen = [a for a in m["args"] if not a.get("value_kind", "").startswith("hidden_")]
            args = types.get(k) or types.get(names[k]) or []
            for a, (kind, name) in zip(seen, args if len(args) == len(seen) else ()):
                a.setdefault("name", name)
                a.setdefault("type_name", kind)
        built = {"ok": True, "chip": use, "rows": listed, "functions": functions, "kernels": [{"name": k} for k in meta], "missing": missing, "problems": []}
        parts.append({"chip": use, "chips": list(found), "elf": elf, "note": note, "meta": meta, "built": built, "names": names, "lines": any(r["line"] for r in listed)})
    return parts


def pick(parts, kernel=None):
    """(the code object, the kernel's name in it), or a refusal that names what there is."""
    there = [(p, k) for p in parts for k in p["meta"]]
    fits = [x for x in there if not kernel or kernel in (x[1], x[0]["names"][x[1]])]
    if len(fits) == 1 or fits and not kernel and len(there) == 1:
        return fits[0]
    names = ", ".join(dict.fromkeys(p["names"][k] if not fits else k for p, k in (fits if kernel and fits else there)[:20]))
    raise Refused((f"There is no kernel called {kernel}. There is: " if kernel and not fits else "Name one kernel. There is: ") + names + (" and more." if len(there) > 20 else "."))


# ---------------------------------------------------------------- building one, for the languages that can be built here

def rust():
    """The folder of the Rust toolchain that has its library's source, or None."""
    rustc = shutil.which("rustc", path=f"{Path.home()}/.cargo/bin:/opt/homebrew/bin:/usr/local/bin:/usr/bin")
    root = Path(subprocess.run([rustc, "--print", "sysroot"], capture_output=True, text=True, timeout=60).stdout.strip()) if rustc else None
    return root if root and (root / "lib/rustlib/src/rust/library/core/src/lib.rs").exists() else None


def _call(args, cwd, timeout=300, **env):
    done = subprocess.run([str(a) for a in args], cwd=cwd, env={**os.environ, **env}, stdin=subprocess.DEVNULL, capture_output=True, text=True, errors="replace", timeout=timeout)
    if done.returncode:
        said = [x for x in done.stderr.splitlines() if re.search(r"\berror\b", x)] or done.stderr.strip().splitlines() or ["no reason given"]
        raise Refused("It didn't build. " + " ".join(said[:3])[:600])
    return done.stdout


def _rust(path, chip, tmp):
    """Rust's own compiler has AMD GPUs as a target, without a ready-made core library. That is built once for each chip, from the source that
    rustup installs beside it, and kept. Rust calls all of this unstable, so it has to be allowed by name."""
    root = rust()
    if not root:
        raise Refused("Rust for an AMD GPU needs rustc and its library's source: rustup component add rust-src.")
    rustc, library = root / "bin/rustc", root / "lib/rustlib/src/rust/library"
    how = ["--edition", "2024", "--target", TRIPLE, "-C", f"target-cpu={chip}", "-C", "panic=abort", "-C", "opt-level=3"]
    version = re.sub(r"[^\w.]+", "-", _call([rustc, "--version"], tmp).strip())
    home = Path(os.environ.get("KERNEL_EXPLORER_RUST_AMD") or Path.home() / ".cache/kernel-explorer/rust-amd") / f"{version}-{chip}"
    if not (home / "libcompiler_builtins.rlib").exists():
        fresh = Path(tmp, "core")
        fresh.mkdir()
        Path(tmp, "builtins.rs").write_text("#![feature(compiler_builtins)]\n#![compiler_builtins]\n#![no_std]\n")      # rustc wants the crate to be there; LLVM needs none of it
        _call(["nice", rustc, "--crate-name", "core", "--crate-type", "rlib", *how, "-Z", "force-unstable-if-unmarked", "--out-dir", fresh, library / "core/src/lib.rs"], tmp, RUSTC_BOOTSTRAP="1")
        _call([rustc, "--crate-name", "compiler_builtins", "--crate-type", "rlib", *how, "-Z", "force-unstable-if-unmarked", "-L", fresh, "--out-dir", fresh, "builtins.rs"], tmp, RUSTC_BOOTSTRAP="1")
        home.parent.mkdir(parents=True, exist_ok=True)
        if not home.exists():
            shutil.move(fresh, home)
    _call([rustc, "--crate-name", "kernel", "--crate-type", "lib", *how, "-g", "-L", home, "--emit=obj=kernel.o", path], tmp, RUSTC_BOOTSTRAP="1")
    return [home / "libcore.rlib"]


def _mlir(path, chip, tmp):
    """A gpu.module with kernels, lowered by MLIR's own passes to LLVM IR. Buffers need fixed sizes, so that a kernel's argument is one pointer."""
    opt, translate = core.LLVM / "mlir-opt", core.LLVM / "mlir-translate"
    if not opt.exists():
        raise Refused("MLIR needs mlir-opt, which comes with Homebrew's llvm.")
    text = _call([opt, path, "--mlir-print-debuginfo", "--pass-pipeline=builtin.module(gpu.module(lower-affine,convert-scf-to-cf,convert-gpu-to-rocdl{chipset=" + chip
                  + " index-bitwidth=64 use-bare-ptr-memref-call-conv=true},reconcile-unrealized-casts))"], tmp)
    alone, n = re.subn(r"^module.*\{\n\s*gpu\.module @\S+(?: (attributes \{.*\}))? \{?(?=\s*(?:loc\(.*\))?$)", lambda m: f"module {m[1] or ''} {{", text, flags=re.M)
    alone, end = re.subn(r"^  \}(?: loc\(.*\))?\n(?=\}(?: loc\(.*\))?$)", "", alone, flags=re.M)
    if (n, end) != (1, 1):
        raise Refused("Put one gpu.module with its kernels in the file, and nothing beside it.")
    Path(tmp, "one.mlir").write_text(alone)
    _call([opt, "one.mlir", "--mlir-print-debuginfo", "--pass-pipeline=builtin.module(ensure-debug-info-scope-on-llvm-func{emission-kind=LineTablesOnly})", "-o", "two.mlir"], tmp)
    _call([translate, "--mlir-to-llvmir", "two.mlir", "-o", "kernel.ll"], tmp)
    _ir(Path(tmp, "kernel.ll"), chip, tmp)


def _ir(path, chip, tmp):
    """LLVM IR, with the few functions of AMD's device library that MLIR and others call for work-item sizes."""
    aim = ["-target", TRIPLE, f"-mcpu={chip}", "-nogpulib"]
    _call([core.LLVM / "clang", "-x", "cl", "-cl-std=CL2.0", *aim, "-O1", "-emit-llvm", "-c", amdcore.INCLUDE / "ockl.cl", "-o", "ockl.bc"], tmp)
    _call([core.LLVM / "clang", "-Wno-override-module", *aim, "-O3", "-Xclang", "-mlink-builtin-bitcode", "-Xclang", "ockl.bc", "-c", path, "-o", "kernel.o"], tmp)


def make(path, chip="gfx942"):
    """The code object of a source file, as `read` gives it. The file is built where it is, so what it includes is found."""
    path = Path(path).resolve()
    if chip not in amdcore.CHIPS:
        raise Refused(f"Unknown GPU: {chip}. There is {', '.join(amdcore.CHIPS)}.")
    if amdcore.status()["missing"]:
        raise Refused("This needs " + amdcore.status()["missing"][0] + ".")
    end = path.suffix.lower()
    with tempfile.TemporaryDirectory(prefix="amdx-") as tmp:
        try:
            own = {".rs": _rust, ".mlir": _mlir, ".ll": _ir}.get(end)
            link = own(path, chip, tmp) if own else None
            if not own:
                if end not in SOURCES:
                    raise Refused(f"Nothing here builds {end or 'this kind of file'} for an AMD GPU. Build it with its own compiler and give the code object (.hsaco or .o) it makes.")
                how = [] if end == ".s" else ["-O3", "-g", "-ffreestanding", *(["-std=c++20"] if SOURCES[end] == "C++" else ["-std=c23"])]
                _call([core.LLVM / ("clang++" if SOURCES[end] == "C++" else "clang"), "-target", TRIPLE, f"-mcpu={chip}", "-nogpulib", *how, "-c", path, "-o", "kernel.o"], tmp)
        except subprocess.TimeoutExpired:
            raise Refused("The compiler took over five minutes, so it was stopped.") from None
        return read(Path(tmp, "kernel.o"), chip, link)


def load(path, chip=None):
    """The code objects of any file: a source this can build, or one that is built already."""
    return make(path, chip or "gfx942") if Path(path).suffix.lower() in SOURCES else read(path, chip)
