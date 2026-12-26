"""Runs a build for a chip this Mac can't run itself: AVX-512 in Bochs, SVE and RISC-V in QEMU, with no operating system inside either.

The object file is the one the listing is made from: same compiler, same flags. bare/ holds the few instructions that start each machine and
the C that fills the buffers, calls the kernel once and prints them. The same source then runs on this Mac's own core, and the two results are
laid side by side. An emulator shows that the code is right and how many instructions ran. It says nothing of how fast a chip is, so there is no
time here and none may be made from the count.
"""
from __future__ import annotations

import array
import collections
import functools
import gzip
import json
import math
import os
import re
import shutil
import struct
import subprocess
import tempfile
from pathlib import Path

import anyfn
import catalog
import core

BARE = core.HERE / "bare"
Refused = core.Refused
BASE = {"arm64": 0x40200000, "x86_64": 0x10000, "riscv64": 0x80000000}
PLAIN = {"arm64": ["-march=armv8-a"], "x86_64": ["-march=x86-64"], "riscv64": ["-march=rv64gc"]}       # for bare.c, which starts before anything is known
MOST_BYTES, MOST_OUT = 8 << 20, 256 << 10
SECONDS = 40
UNDEFINED = {"arm64": 0, "x86_64": 6, "riscv64": 2}       # each processor's number for "no such instruction"
_kept: collections.OrderedDict = collections.OrderedDict()        # the last native results, since many chips are compared with one


# ---------------------------------------------------------------- what a build uses

@functools.lru_cache(None)
def _sets():
    """LLVM's name of every x86 instruction form -> the instruction sets it needs, from the instruction atlas's data."""
    d = json.loads(gzip.decompress((core.HERE / "isa/data/x86_64.json.gz").read_bytes()))
    return {f["op"]: f["ext"] for f in d["forms"]}


def uses(asm):
    """The instruction sets an x86 build uses: {name: an instruction that needs it}. llvm-mc names each instruction's form and the atlas knows its needs."""
    got = subprocess.run([str(core.LLVM / "llvm-mc"), "-triple=x86_64-apple-macos13", "-show-inst"], input=asm, capture_output=True, text=True, timeout=30)
    if got.returncode:
        raise Refused("llvm-mc couldn't read the build back: " + (got.stderr.strip().splitlines() or ["it failed"])[0][-200:])
    out, line = {}, ""
    for text in got.stdout.splitlines():
        if text.strip() and not text.strip().startswith(("#", "<", ".", "##")):
            line = re.split(r"\s*#+ *<MCInst", text)[0].strip().replace("\t", " ")
        m = re.search(r"<MCInst #\d+ (\w+)", text)
        if m:
            for need in _sets().get(m[1], []):
                for one in need.split("+") if isinstance(need, str) else []:
                    out.setdefault(one, line)
    return out


def lacks(place, used):
    """What a build uses that a place doesn't have. Only x86 is asked: there the makers' chips differ most, and Bochs has no model of AMD's."""
    return {} if place not in catalog.MADE["has"] else {k: v for k, v in used.items() if k not in catalog.MADE["has"][place]}


def _asm(tmp, source, compiler, target, flags, lang):
    cmd, tflags, _, _ = core._base(compiler, target, lang)
    file = "kernel.cpp" if lang == "c++" else "kernel.c"
    Path(tmp, file).write_text(source)
    code, _, err = core._call([*cmd, *tflags, *core.check_flags(flags), "-fno-exceptions", "-S", file, "-o", "check.s"], tmp, 30)
    if code != 0:
        found = [x["text"] for x in core._problems(err) if x["level"] == "error"]
        raise Refused(found[0] if found else "The build failed.")
    return Path(tmp, "check.s").read_text()


def choose(source, p, compiler, target, flags, lang):
    """The first of a chip's places that has every instruction set this very build uses."""
    source = p.get("unit", source)
    goal = core.TARGETS[target]
    if goal["arch"] != "x86_64":
        return goal["runs_in"][0]
    with tempfile.TemporaryDirectory(prefix="cpux-") as tmp:
        used = uses(_asm(tmp, source, compiler, target, flags, lang))
    short = []
    for place in goal["runs_in"]:
        gone = lacks(place, used)
        if not gone:
            return place
        short.append(f"{catalog.RUNNERS[place]['label']}, has no {', '.join(sorted(gone))} (used by “{next(iter(gone.values()))}”)")
    raise Refused(f"Nothing here can run this {goal['label']} build: {'; '.join(short)}.")


# ---------------------------------------------------------------- the program for a bare machine

def linker():
    """An ELF linker for RISC-V. Apple's own ld links the other two."""
    home = Path.home()
    for path in (core.LLVM / "ld.lld", Path("/opt/homebrew/opt/lld/bin/ld.lld"), Path("/opt/homebrew/bin/ld.lld"),
                 *sorted(home.glob(".rustup/toolchains/*/lib/rustlib/*/bin/rust-lld"), reverse=True)):
        if path.exists():
            return [str(path)] + (["-flavor", "gnu"] if path.name == "rust-lld" else [])
    raise Refused("Running RISC-V needs an ELF linker, and there is none here. Rust's toolchain has one, and so does Homebrew: brew install lld.")


def _job(p, n, lang):
    """The two files that say how to call this kernel: job.h for bare.c, and the call itself in the kernel's own language."""
    kinds = {"float": 0, "double": 1}
    lengths, decl, args, rows, k = iter(core.counts(p, n)[0]), [], [], [], 0
    for x in p["params"]:
        if x["role"] == "n":
            decl.append(x["type"])
            args.append(f"({x['type']})n")
        elif x["role"] == "scalar":
            decl.append(x["type"])
            args.append(f"({x['type']})({float(core.evaluate(x['value'], n))!r})")
        else:
            decl.append(("" if x["out"] else "const ") + x["type"] + " *")
            args.append(f"({x['type']} *)buf[{k}]")
            rows.append(f"{{{core.TYPES[x['type']][1]}, {next(lengths)}, {kinds.get(x['type'], 2)}, {int(x['out'])}}}")
            k += 1
    header = f"#define NP {k}\n#define N {n}ull\nstatic const Param params[] = {{ {', '.join(rows) or '{0}'} }};\nvoid call_(uint64_t n, char **buf);\n#define call(n) call_(n, buf)\n"
    call = ("#include <stddef.h>\n#include <stdint.h>\n" + f"void kernel({', '.join(decl)});\n" + ('extern "C" ' if lang == "c++" else "")
            + f"void call_(uint64_t n, char **buf) {{ kernel({', '.join(args)}); }}\n")
    return header, call


def _macho(data):
    """(where it goes, the bytes, where it starts) of a program Apple's ld linked for a machine with no system."""
    at, parts, entry = 32, [], None
    for _ in range(struct.unpack_from("<I", data, 16)[0]):
        command, size = struct.unpack_from("<II", data, at)
        if command == 0x19 and not data[at + 8:at + 24].startswith(b"__LINKEDIT"):
            address, length, offset, held = struct.unpack_from("<QQQQ", data, at + 24)
            if length:
                parts.append((address, data[offset:offset + held].ljust(length, b"\0")))
        elif command == 5:                              # the first registers: pc on ARM, rip on x86
            entry = struct.unpack_from("<Q", data, at + 16 + 8 * (32 if struct.unpack_from("<I", data, 4)[0] == 0x100000c else 16))[0]
        at += size
    low = min(a for a, _ in parts)
    out = bytearray(max(a + len(b) for a, b in parts) - low)
    for a, b in parts:
        out[a - low:a - low + len(b)] = b
    return low, bytes(out), entry


def _program(tmp, source, p, n, compiler, target, flags, lang):
    """Everything for one run in `tmp`: the kernel's own object file, the rest around it, and the emulator's input."""
    arch = core.TARGETS[target]["arch"]
    cmd, tflags, _, _ = core._base(compiler, target, lang)
    ext = "cpp" if lang == "c++" else "c"
    header, call = (anyfn.job(p, n), "") if p.get("call") else _job(p, n, lang)
    source = p.get("unit", source)
    if p.get("call"):
        shutil.copy(anyfn.CALLS / "shared.h", tmp)
    for name, text in ((f"kernel.{ext}", source), ("job.h", header), (f"call.{ext}", call)):
        Path(tmp, name).write_text(text)
    for f in ("bare.c", f"{arch}.s", "boot.s"):
        shutil.copy(BARE / f, tmp)
    clang = str(core.LLVM / "clang")
    if not Path(clang).exists():
        raise Refused("Simulating needs Homebrew's LLVM: brew install llvm.")
    plain = [clang, f"--target={core.TRIPLES[arch]}", *PLAIN[arch]] + (["-mabi=lp64d", "-mcmodel=medany"] if arch == "riscv64" else [])
    quiet = ["-w", "-ffreestanding", "-fno-builtin", "-fno-stack-protector", "-fno-vectorize", "-fno-slp-vectorize"]
    objects = ["start.o", "kernel.o", "call.o", "bare.o"]
    if arch == "riscv64":
        link = [*linker(), "-e", "start_", f"-Ttext={BASE[arch]:#x}", *objects, "-o", "program"]
    else:                                               # Apple's ld, as for firmware: no system, no loader
        link = ["/usr/bin/ld", "-arch", arch, "-preload", "-static", "-e", "start_", "-pagezero_size", "0", "-segaddr", "__TEXT", f"{BASE[arch]:#x}", *objects, "-o", "program"]
    steps = [[*cmd, *tflags, *core.check_flags(flags), "-fno-exceptions", "-c", f"kernel.{ext}", "-o", "kernel.o"],
             [*plain[:2], *(["-march=rv64gcv"] if arch == "riscv64" else []), "-c", f"{arch}.s", "-o", "start.o"],
             [*plain, "-O1", *quiet, *(["-x", "c++"] if lang == "c++" else []), "-c", f"call.{ext}", "-o", "call.o"], [*plain, "-O1", *quiet, "-c", "bare.c", "-o", "bare.o"], link]
    if arch == "x86_64":
        steps[:0] = [[clang, "--target=x86_64-none-elf", "-c", "boot.s", "-o", "boot.o"],                 # ELF, whose assembler settles the differences of labels itself
                     [str(core.LLVM / "llvm-objcopy"), "-O", "binary", "-j", ".text", "boot.o", "boot"]]
    for step in steps:
        code, _, err = core._call(step, tmp, 30)
        if code != 0:
            gone = sorted(set(re.findall(r'(?:undefined symbol: |^  "?_)([\w.$]+)"?(?=, referenced|$)', err, re.M)))
            if gone:
                raise Refused(f"The kernel calls {', '.join(gone[:4])}, which is in a system library, and the emulated machine has no system.")
            found = [x["text"] for x in core._problems(err) if x["level"] == "error"]
            raise Refused(found[0] if found else (err.strip().splitlines() or ["The build failed."])[-1][:300])


def _machine(tmp, arch, place):
    """The command that runs the program in `tmp`, and (address, bytes) of what it runs."""
    r, tool = catalog.RUNNERS[place], catalog.runner_path(place)
    if not tool:
        raise Refused(f"{r['tool']} isn't installed.")
    data = Path(tmp, "program").read_bytes()
    qemu = [tool, "-M", "virt", "-cpu", r["cpu"], "-m", "64M", "-display", "none", "-monitor", "none", "-serial", "stdio", "-nodefaults", "-no-reboot", "-icount", "shift=0,sleep=off"]
    if arch == "riscv64":
        return [*qemu, "-bios", "none", "-kernel", "program"], None
    low, image, entry = _macho(data)
    if arch == "arm64":
        Path(tmp, "image").write_bytes(image)
        return [*qemu, "-device", f"loader,file=image,addr={low:#x},force-raw=on", "-device", f"loader,addr={entry:#x},cpu-num=0"], (low, image)
    boot = bytearray(Path(tmp, "boot").read_bytes())
    pieces = (len(image) + 32767) // 32768
    if pieces > 16:
        raise Refused("The program is over 512 KB, more than the emulated machine's start-up can load.")
    struct.pack_into("<IH", boot, 502, entry, pieces)
    disk = bytes(boot) + image.ljust(pieces * 32768, b"\0")
    cylinder = 16 * 63 * 512
    Path(tmp, "disk").write_bytes(disk.ljust(-(-len(disk) // cylinder) * cylinder, b"\0"))
    share = Path(tool).resolve().parents[1] / "share/bochs"
    Path(tmp, "rc").write_text(f"cpu: model={r['cpu']}, count=1, ips=50000000, reset_on_triple_fault=0\nmegs: 64\nromimage: file={share}/BIOS-bochs-latest\n"
                               f"vgaromimage: file={share}/VGABIOS-lgpl-latest.bin\nata0-master: type=disk, path=disk, mode=flat\nboot: disk\n"
                               "display_library: nogui\nport_e9_hack: enabled=1\nlog: log\npanic: action=fatal\n")
    return [tool, "-q", "-f", "rc"], (low, image)


def _stopped(arch, kind, pc, image):
    """A fault in words, with the instruction when it is one the machine doesn't have."""
    number = kind >> 26 if arch == "arm64" else kind & 63
    if number != UNDEFINED[arch]:
        return f"It stopped on a fault (number {number}) at {pc:#x}. Check n and the buffer lengths in the //@ lines."
    said = ""
    if image and image[0] <= pc < image[0] + len(image[1]):
        code = image[1][pc - image[0]:][:4 if arch == "arm64" else 15]
        got = subprocess.run([str(core.LLVM / "llvm-mc"), f"-triple={core.TRIPLES[arch]}", "--disassemble", "-mattr=+all" if arch == "arm64" else "--output-asm-variant=1"],
                             input=" ".join(f"{b:#04x}" for b in code), capture_output=True, text=True).stdout
        said = next((f": “{' '.join(x.split())}”" for x in got.splitlines() if x.strip() and not x.strip().startswith(".")), "")
    return f"It stopped on an instruction this processor doesn't have{said}."


# ---------------------------------------------------------------- running and comparing

def size(p, n=None):
    """The n to simulate: the one asked for, unless its buffers are more than an emulated machine should print."""
    n = int(n or p["n"])
    if not 1 <= n <= 999_999_999:
        raise Refused("n must be from 1 to 999999999.")
    if p.get("call"):
        return anyfn.fitting(p, n) if p["scaled"] else 1
    lengths, total = core.counts(p, n)
    out = sum(c * core.TYPES[x["type"]][1] for x, c in zip([x for x in p["params"] if x["role"] == "buffer"], lengths) if x["out"])
    return n if total <= MOST_BYTES and out <= MOST_OUT else min(n, 256)


def native(source, p, flags, lang, n):
    """The same source's results on this Mac's own core: {kernel, reference}. Built with the same flags, less those that name a processor."""
    flags = " ".join(f for f in core.check_flags(flags) if not f.startswith("-m"))
    key = (p.get("unit", source), flags, lang, n)
    if key not in _kept:
        out = {}
        compiler = next((k for k, t in core.tools()["compilers"].items() if t["kind"] == "clang"), "clang")
        for function in ("kernel", "reference") if p["reference"] else ("kernel",):
            with tempfile.TemporaryDirectory(prefix="cpux-") as tmp:
                core._build(tmp, source, p, compiler, "arm-native", flags, lang, function)
                core._execute(tmp, function, ["dump", n, 1, 1, "out.bin", *core._given(p, n)], 15)
                out[function] = Path(tmp, "out.bin").read_bytes()
        _kept[key] = out
        while len(_kept) > 4:
            _kept.popitem(last=False)
    return _kept[key]


def compare(p, n, a, b):
    """Two results. Whole numbers must be the same bits. Floating-point ones may differ within the source's tolerance, 1e-5 unless it says: chips with
    a fused multiply-add round once where others round twice, and -ffast-math lets a compiler add in another order for each vector length."""
    limit = p["tolerance"] if p["tolerance"] is not None else 1e-5
    if a == b:
        return {"ok": True, "same": True, "max": 0.0, "tolerance": limit, "n": n}
    if p.get("call"):
        got = {"buffer": None, "index": None, **anyfn.compare(p, a, b), "tolerance": limit, "n": n}
        return {**got, "ok": got["same"] or got["max"] is not None and got["max"] <= limit}
    out, off = {"ok": True, "same": False, "max": 0.0, "tolerance": limit, "n": n, "buffer": None, "index": None}, 0
    for x, count in zip([x for x in p["params"] if x["role"] == "buffer"], core.counts(p, n)[0]):
        if not x["out"]:
            continue
        code, width = core.TYPES[x["type"]]
        u, v = array.array(code, a[off:off + count * width]), array.array(code, b[off:off + count * width])
        off += count * width
        for i, (g, h) in enumerate(zip(u, v)):
            if g == h or g != g and h != h:
                continue
            real = code in "fd"
            d = abs(g - h) / max(abs(g), abs(h), 1e-300) if real and math.isfinite(g) and math.isfinite(h) else math.inf
            if out["max"] is not None and d > out["max"]:
                out.update(max=d if math.isfinite(d) else None, buffer=x["name"], index=i)
            out["ok"] = out["ok"] and d <= limit
    if len(a) != len(b):
        raise Refused(f"The outputs should be as long as each other, but they hold {len(a):,} and {len(b):,} bytes.")
    return out


def checked(source, p, flags, lang, n, result):
    """A result against the same code run natively, and against reference() run natively when the source has one."""
    mine = native(source, p, flags, lang, n)
    out = {"native": compare(p, n, result, mine["kernel"])}
    if "reference" in mine:
        out["reference"] = compare(p, n, result, mine["reference"])
    return out


def translated(source, target, flags="-O3", lang="c", n=None, compiler="clang", function=None):
    """One run in Rosetta 2 for its result alone: no time, so nobody takes this Mac's cycles for the chip's."""
    p = core.plan(source, lang, function, target)
    n = size(p, n)
    if not core.tools()["rosetta"]:
        raise Refused("Rosetta 2 isn't installed, so x86 builds can't run on this Mac.")
    with core.MEASURE, tempfile.TemporaryDirectory(prefix="cpux-") as tmp:
        core._build(tmp, source, p, compiler, target, flags, lang)
        core._execute(tmp, "kernel", ["dump", n, 1, 1, "out.bin", *core._given(p, n)], 15)
        result = Path(tmp, "out.bin").read_bytes()
        return {"kind": "translated", "place": "rosetta", "label": catalog.RUNNERS["rosetta"]["label"], "n": n, **checked(source, p, flags, lang, n, result)}


def run(source, target, compiler="clang", flags="-O3", lang="c", n=None, place=None, function=None):
    """One run in an emulator: {kind: simulated, instructions, vector_bytes, native, reference, output}. There is no time in it."""
    p, goal = core.plan(source, lang, function, target), core.TARGETS[target]
    place = place or choose(source, p, compiler, target, flags, lang)
    asked, n, arch = int(n or p["n"]), size(p, n), goal["arch"]
    with core.MEASURE, tempfile.TemporaryDirectory(prefix="cpux-") as tmp:         # one at a time, and never beside something that is measured
        _program(tmp, source, p, n, compiler, target, flags, lang)
        cmd, image = _machine(tmp, arch, place)
        real = os.path.realpath(tmp)
        code, out, err = core._call(["/usr/bin/sandbox-exec", "-p", core.SANDBOX.format(tmp=real), *cmd], real, SECONDS)
        if code is None:
            raise Refused(f"The emulator took over {SECONDS} seconds, so it was stopped. Try a smaller n.")
        said = dict(re.findall(r"^@([VIFE]) ?(.*)$", out.replace("\r", ""), re.M))
        if "F" in said:
            raise Refused(_stopped(arch, *(int(x, 16) for x in said["F"].split()), image))
        if "E" not in said:
            raise Refused(f"{catalog.RUNNERS[place]['label']} ended without a result. " + (err.strip().splitlines() or [""])[-1][:200])
        result = b"".join(bytes.fromhex(x) for x in re.findall(r"^@D (.*)$", out.replace("\r", ""), re.M))
        r = catalog.RUNNERS[place]
        got = {"kind": "simulated", "place": place, "label": r["label"], "target": target, "n": n, "calls": 1, "instructions": int(said["I"], 16), "instructions_per_element": int(said["I"], 16) / n,
               "vector_bytes": int(said["V"], 16), "output": {"n": n, "bytes": result}, "notes": [r["note"]] if r.get("note") else [], **checked(source, p, flags, lang, n, result)}
        if p.get("call"):
            got.update(function=p["function"], says=p["says"] if n == p["n"] else anyfn.sized(p, n)["says"])
        if n != asked and p.get("scaled", True):
            got["notes"].append(f"It ran at n = {n}, because the buffers for {asked:,} are more than an emulated machine should print.")
    return got
