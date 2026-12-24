"""The Tenstorrent explorer's engine: build a bare-metal kernel for one Tensix tile, show its RISC-V code with the Tensix
instructions decoded, and run it in ttsim (https://github.com/tenstorrent/ttsim).

ttsim says what a kernel computes, not how fast: its README says it isn't cycle-accurate. So nothing here is a speed.
It also lacks some instructions and refuses some modes. audit/audit.json holds what audit/ found by comparing ttsim with
tenstorrent/tt-isa-documentation, and the listing marks every instruction it has something to say about.
"""
from __future__ import annotations

import functools
import json
import os
import re
import shutil
import struct
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parent / "cpu"), str(HERE)]
import core  # noqa: E402
import hazards  # noqa: E402
import pipeline  # noqa: E402

Refused = core.Refused
HOME = Path(os.environ.get("KERNEL_EXPLORER_HOME", Path.home() / ".cache/kernel-explorer"))
TTSIM = {"repo": "https://github.com/tenstorrent/ttsim.git", "tag": "v1.19.0", "commit": "94604793852c225bfc6cce67ab18ca8c0ee8f6f3"}
DOCS = {"repo": "https://github.com/tenstorrent/tt-isa-documentation.git", "commit": "8c71bed9ac974ad6051ad9a4de89a5cdb9d5d596"}
CHIPS = {"wh": {"label": "Wormhole"}, "bh": {"label": "Blackhole"}}
# The cores of a tile a kernel can use, by the job each has in TT-Metal, and where its code goes in L1 (16 KB each).
CORES = {"brisc": 0x0, "unpack": 0x6000, "math": 0xA000, "pack": 0xE000}
CORE_NAMES = {"brisc": "RISC-V B (data movement)", "unpack": "RISC-V T0 (unpack)", "math": "RISC-V T1 (math)", "pack": "RISC-V T2 (pack)"}
ROOM = {"brisc": 0x6000, "unpack": 0x4000, "math": 0x4000, "pack": 0x4000}
DONE = 0x12000
DATA, DATA_END = 0x20000, 0x160000
TARGET = ["--target=riscv32-unknown-elf", "-march=rv32im", "-mabi=ilp32"]
TYPES = {"f32": ("f", 4), "u32": ("I", 4), "i32": ("i", 4), "u16": ("H", 2), "u8": ("B", 1)}
START = """.section .start,"ax"
.globl _start
_start:
  li sp, 0xFFB007F0
  call {name}
{sync}  li t0, {done}
  li t1, 1
  sw t1, 0(t0)
1:
  j 1b
"""
# The kernel returns once its Tensix instructions are pushed. This waits until they have finished too (TTSync.md).
SYNC = "  li t0, 0xFFE80004\n  sw zero, 0(t0)\n  lw t1, 0(t0)\n  mv zero, t1\n"
SCRIPT = """SECTIONS {{ . = {base:#x}; .text : {{ *(.start) *(.text*) *(.rodata*) *(.srodata*) *(.data*) *(.sdata*) *(.bss*) *(.sbss*) *(COMMON) }}
ASSERT(. <= {end:#x}, "too large") /DISCARD/ : {{ *(.comment*) *(.riscv*) *(.note*) *(.eh_frame*) *(.debug*) }} }}"""


# ---------------------------------------------------------------- tools

def source_dir():
    return HOME / f"ttsim-{TTSIM['tag']}"


def library(chip):
    return source_dir() / "src/_out" / f"release_{chip}" / "libttsim.so"


@functools.cache
def linker():
    for path in (core.LLVM / "ld.lld", shutil.which("ld.lld", path="/opt/homebrew/bin:/usr/local/bin:/usr/bin")):
        if path and Path(path).exists():
            return str(path)
    rustc = shutil.which("rustc", path=f"/opt/homebrew/bin:{Path.home()}/.cargo/bin:/usr/local/bin:/usr/bin")
    if rustc:
        root = subprocess.run([rustc, "--print", "sysroot"], capture_output=True, text=True).stdout.strip()
        found = next(iter(Path(root).glob("lib/rustlib/*/bin/gcc-ld/ld.lld")), None)
        if found:
            return str(found)
    return None


def status():
    clang = core.LLVM / "clang"
    missing = []
    if not clang.exists():
        missing.append("Homebrew's llvm (brew install llvm), because Apple's Clang can't build for RISC-V")
    if not linker():
        missing.append("a linker for RISC-V: Rust has one, or brew install lld")
    return {"ready": not missing and all(library(c).exists() for c in CHIPS), "missing": missing, "ttsim": TTSIM, "docs": DOCS,
            "built": [c for c in CHIPS if library(c).exists()]}


def setup(say=print):
    """Fetch ttsim's source at the pinned tag and build it here (about 1 MB and half a minute). Nothing is installed."""
    where = source_dir()
    if not (where / "make.py").exists():
        say(f"Fetching ttsim {TTSIM['tag']} from GitHub")
        HOME.mkdir(parents=True, exist_ok=True)
        subprocess.run(["git", "clone", "-q", "--depth", "1", "--branch", TTSIM["tag"], TTSIM["repo"], str(where)], check=True)
    head = subprocess.run(["git", "-C", str(where), "rev-parse", "HEAD"], capture_output=True, text=True).stdout.strip()
    if head != TTSIM["commit"]:
        raise Refused(f"ttsim's {TTSIM['tag']} is {head[:12]}, not the {TTSIM['commit'][:12]} this explorer was checked with. Nothing was built.")
    rules = where / "src/rules.py"
    text = rules.read_text()
    if "-Wno-unused-const-variable" not in text:         # Clang warns about one constant, and ttsim's build stops on any message
        rules.write_text(text.replace("'-Werror', '-MMD'", "'-Werror', '-Wno-unused-const-variable', '-MMD'"))
    say("Building ttsim for Wormhole and Blackhole")
    got = subprocess.run([sys.executable, "make.py", "-j3", *(f"src/_out/release_{c}/libttsim.so" for c in CHIPS)], cwd=where, capture_output=True, text=True)
    if got.returncode or not all(library(c).exists() for c in CHIPS):
        raise Refused("ttsim didn't build:\n" + (got.stdout + got.stderr)[-1500:])
    say("Ready")


def docs(say=print):
    """tt-isa-documentation at the commit the audit read (12 MB). Only the audit needs it."""
    where = HOME / f"tt-isa-{DOCS['commit'][:12]}"
    if not where.exists():
        say("Fetching tt-isa-documentation from GitHub")
        subprocess.run(["git", "init", "-q", str(where)], check=True)
        subprocess.run(["git", "-C", str(where), "fetch", "-q", "--depth", "1", DOCS["repo"], DOCS["commit"]], check=True)
        subprocess.run(["git", "-C", str(where), "checkout", "-q", "FETCH_HEAD"], check=True)
    return where


# ---------------------------------------------------------------- the Tensix instructions

@functools.cache
def isa(chip):
    """ttsim's own table: {name: {opcode, args: [(name, high, low)], unsupported}}. The audit checked it against the docs."""
    raw = json.loads((source_dir() / f"data/{chip}/tensix_isa.json").read_text())
    out = {}
    for name, x in raw.items():
        args = [(a, *map(int, bits.split(":"))) for a, bits in x.get("args", {}).items()]
        out[name] = {"opcode": x["opcode"], "args": sorted(args, key=lambda a: -a[1]), "unsupported": bool(x.get("unsupported"))}
    return out


@functools.cache
def audit():
    file = HERE / "audit/audit.json"
    return json.loads(file.read_text()) if file.exists() else {"chips": {}}


def encode(chip, name, **args):
    x = isa(chip)[name]
    word = x["opcode"] << 24
    known = {a[0]: a for a in x["args"]}
    for k, v in args.items():
        _, hi, lo = known[k]
        if not 0 <= v < 1 << (hi - lo + 1):
            raise ValueError(f"{name}.{k}={v} doesn't fit bits {hi}:{lo}")
        word |= v << lo
    return word


def decode(chip, word):
    """An instruction's name and arguments, high bits first as TT-Metal's macros take them, or None."""
    for name, x in isa(chip).items():
        if x["opcode"] == word >> 24:
            return name, [(a, word >> lo & (1 << (hi - lo + 1)) - 1) for a, hi, lo in x["args"]]
    return None


@functools.cache
def atlas(name):
    """One of the two sets of tt/isa for links: {every name, in small letters: the instruction}."""
    ins = json.loads((HERE / f"isa/{name}.isa.json").read_text())["instructions"]
    return {k.lower(): x for x in ins for k in [*(a["id"] for a in x.get("also", [])), x["id"]]}


def look_up(chip, name, word=None):
    """Where the atlas has an instruction: this very word of a Tensix one, or a RISC-V one by its name. None if it isn't there."""
    x = atlas("riscv" if word is None else "tensix").get(name.lower())
    if not x:
        return None
    if word is None:
        return f"/atlas/tt-riscv/{x['id']}"
    here, best = CHIPS[chip]["label"].lower(), None
    for f in x["forms"]:
        fixed = [y for y in f["fields"] if "fixed" in y]
        if here not in f.get("absent", []) and all(word >> y["low"] & (1 << y["width"]) - 1 == y["fixed"] for y in fixed):
            n = sum(y["width"] for y in fixed)
            best = max(best or (0, ""), (n, f["id"]), key=lambda b: b[0])
    return f"/atlas/tt/{x['id']}" + (f"#f={best[1]}&x={word.to_bytes(4, 'little').hex()}" if best else "")


def header(chip):
    """tensix.h for one chip: TTI_X(…) puts a fixed instruction in the code, TT_X(…) builds one while running."""
    out = ["#pragma once", "#include <stdint.h>", f"#define TT_CHIP_{'WORMHOLE' if chip == 'wh' else 'BLACKHOLE'} 1",
           "#define L1(type, address) ((volatile type *)(address))",
           "#define TT_PUSH(word) (*(volatile uint32_t *)0xFFE40000 = (word))",
           "#define TTI_WORD(word) __asm__ volatile(\".word %0\" :: \"i\"((uint32_t)(((uint32_t)(word) << 2) | ((uint32_t)(word) >> 30))))",
           # wait until this core's Tensix thread has finished everything pushed so far (TTSync.md)
           "static inline void tensix_sync(void) { volatile uint32_t *p = (volatile uint32_t *)0xFFE80004; *p = 0; (void)*p; }"]
    for name, x in isa(chip).items():
        names = [a[0] for a in x["args"]]
        word = " | ".join([f"0x{x['opcode']:02x}000000u"] + [f"((uint32_t)({a}) & {(1 << (hi - lo + 1)) - 1:#x}u) << {lo}" for a, hi, lo in x["args"]])
        sig = ", ".join(names)
        if x["unsupported"]:
            sig, word = "word24", f"0x{x['opcode']:02x}000000u | ((uint32_t)(word24) & 0xffffffu)"
        out += [f"#define TT_OP_{name}({sig}) ({word})", f"#define TTI_{name}({sig}) TTI_WORD(TT_OP_{name}({sig}))",
                f"#define TT_{name}({sig}) TT_PUSH(TT_OP_{name}({sig}))"]
    return "\n".join(out) + "\n" + (HERE / "helpers.h").read_text()


# ---------------------------------------------------------------- the plan: which cores, which buffers

def plan(source):
    """The functions the source has, and its buffers from //@ lines: //@ x: f32[64] = 1, 2, 3   and   //@ out y: f32[64]"""
    if len(source) > core.MAX_SOURCE:
        raise Refused("The source is over 200 KB.")
    code = core.blank_comments(source)
    cores = [c for c in CORES if re.search(rf"\bvoid\s+{c}\s*\(\s*(void)?\s*\)\s*\{{", code)]
    if not cores:
        raise Refused("Write at least one of these functions: void brisc(), void unpack(), void math(), void pack().")
    buffers, at = [], DATA
    for line in re.findall(r"^\s*//@\s*(.+?)\s*$", source, re.M):
        m = re.fullmatch(r"(out\s+)?(\w+)\s*:\s*(\w+)\s*\[\s*(\d+)\s*\]\s*(?:=\s*(.+))?", line)
        if not m:
            raise Refused(f"“//@ {line}” isn't a buffer. Write //@ x: f32[64] = 1, 2, 3 for an input or //@ out y: f32[64] for a result.")
        out, name, kind, count, values = bool(m[1]), m[2], m[3], int(m[4]), m[5]
        if kind not in TYPES:
            raise Refused(f"The type “{kind}” isn't known. Use {', '.join(TYPES)}.")
        code_, width = TYPES[kind]
        size = count * width
        if not count or at + size > DATA_END:
            raise Refused(f"{name} doesn't fit. The buffers share {(DATA_END - DATA) >> 10} KB of L1.")
        if any(b["name"] == name for b in buffers) or not re.fullmatch(r"[a-z]\w*", name):
            raise Refused(f"Choose another name for the buffer “{name}”: lowercase, and used once.")
        nums = []
        if values:
            step = re.fullmatch(r"(-?[\d.]+)\s*\.\.\s*(-?[\d.]+)", values)
            try:
                if step:                                  # a .. b, spread evenly over the buffer
                    a, b = float(step[1]), float(step[2])
                    nums = [a + (b - a) * i / max(1, count - 1) for i in range(count)]
                else:
                    nums = [float(v) if kind == "f32" else int(v, 0) for v in (x.strip() for x in values.split(","))]
                nums = [v if kind == "f32" else int(v) for v in nums]
                nums = (nums * (count // len(nums) + 1))[:count]
                data = struct.pack(f"<{count}{code_}", *nums)
            except (ValueError, struct.error, OverflowError) as err:
                raise Refused(f"{name}'s values don't fit {kind}: {values[:60]}") from err
        else:
            data = bytes(size)
        buffers.append({"name": name, "type": kind, "count": count, "bytes": size, "address": at, "out": out, "data": data})
        at = (at + size + 63) & ~63
    return {"cores": cores, "buffers": buffers}


def _defines(p):
    return [f"-D{b['name'].upper()}=((volatile {_ctype(b['type'])}*){b['address']:#x}u)" for b in p["buffers"]] + \
           [f"-D{b['name'].upper()}_COUNT={b['count']}" for b in p["buffers"]]


def _ctype(kind):
    return {"f32": "float", "u32": "uint32_t", "i32": "int32_t", "u16": "uint16_t", "u8": "uint8_t"}[kind]


# ---------------------------------------------------------------- compile

def _clang(tmp, args, timeout=30):
    code, _, err = core._call([str(core.LLVM / "clang"), *TARGET, "-ffreestanding", "-fno-pic", "-mcmodel=medany", "-mno-relax",
                               "-fno-exceptions", "-I.", *args], tmp, timeout)
    if code is None:
        raise Refused("The compiler took over 30 seconds, so it was stopped.")
    return code, err


def compile_kernel(source, chip="bh", flags="-O2", lang="c"):
    """The listing of every core's function: RISC-V, with the Tensix instructions decoded and what the audit says of them."""
    if chip not in CHIPS:
        raise Refused("Unknown chip.")
    if not (source_dir() / "make.py").exists():
        raise Refused("ttsim isn't set up yet. Run python3 explorer.py tt-setup.")
    p = plan(source)
    mine = core.check_flags(flags)
    file = "kernel.cpp" if lang == "c++" else "kernel.c"
    with tempfile.TemporaryDirectory(prefix="ttx-") as tmp:
        Path(tmp, file).write_text(source)
        Path(tmp, "tensix.h").write_text(header(chip))
        code, err = _clang(tmp, [*mine, *_defines(p), "-g1", "-S", file, "-o", "kernel.s"])
        asm = Path(tmp, "kernel.s").read_text() if code == 0 else ""
    out = {"ok": code == 0, "chip": chip, "problems": core._problems(err), "command": " ".join(["clang", *TARGET, *mine]),
           "plan": {"cores": p["cores"], "buffers": [{k: v for k, v in b.items() if k != "data"} for b in p["buffers"]]}}
    if code != 0 and not out["problems"]:
        out["problems"] = [{"line": 1, "col": 1, "level": "error", "text": (err.strip().splitlines() or ["The build failed."])[-1][:300]}]
    if code == 0:
        out.update(listing(asm, chip))
        out["unchecked"] = sorted(set(re.findall(r"\bTT_([A-Z]\w*)\s*\(", core.blank_comments(source))) - {"OP"})
    return out


def listing(asm, chip):
    rows, functions, line, fn, used, own = [], [], None, None, {}, set()
    for raw in asm.splitlines():
        s = raw.split("#", 1)[0].rstrip()
        bare = s.strip()
        if not bare:
            continue
        if re.match(r"\.file\s+\d+\s", bare):
            if not re.search(r'tensix\.h"', bare):
                own.add(bare.split()[1])
            continue
        m = re.match(r"\.loc\s+(\d+)\s+(\d+)", bare)
        if m:
            line = int(m[2]) or None if m[1] in own else None      # lines of tensix.h aren't lines of the source
            continue
        if re.match(r"\.section|\.data|\.bss", bare) and ".text" not in bare:
            fn = None
            continue
        m = re.match(r"^([\w.$]+):$", s)
        if m:
            name = m[1]
            if name.startswith((".Lfunc", ".Ltmp", ".Lpcrel_hi")):
                continue
            if not name.startswith(".L"):
                fn, line = re.sub(r"^_Z\d+([a-z]+?)v$", r"\1", name), None
                functions.append({"name": CORE_NAMES.get(fn, fn), "id": fn, "start": len(rows)})
            elif fn:
                rows.append({"label": name})
            continue
        if fn is None:
            continue
        m = re.match(r"\.word\s+(-?\d+|0x[0-9a-f]+)$", bare)
        if m:
            rot = int(m[1], 0) & 0xffffffff
            word = (rot >> 2) | (rot << 30) & 0xffffffff
            got = decode(chip, word)
            if got:
                name, args = got
                used[name] = used.get(name, 0) + 1
                rows.append({"text": name + "\t" + ", ".join(f"{a}={v}" for a, v in args), "op": name, "line": line, "vec": "tensix",
                             "word": word, "flag": flag(chip, name, word), "atlas": look_up(chip, name, word)})
            else:
                rows.append({"text": f".word\t{word:#010x}", "op": ".word", "line": line, "vec": None,
                             "flag": {"level": "no", "text": "Not a Tensix instruction", "title": "Pushing it is UndefinedBehavior (PushTensixInstruction.md)."}})
            continue
        if bare.startswith("."):
            continue
        op, _, args = bare.partition("\t")
        rows.append({"text": op + ("\t" + args.strip() if args.strip() else ""), "op": op, "line": line, "vec": None, "flag": None, "atlas": look_up(chip, op)})
    for i, f in enumerate(functions):
        f["end"] = functions[i + 1]["start"] if i + 1 < len(functions) else len(rows)
    functions = [f for f in functions if f["end"] > f["start"]]
    early = mark_early_reads(rows, chip)
    pipe = pipeline.model(rows, functions, chip, atlas("tensix"))
    return {"rows": rows, "functions": functions, "early": early, "pipeline": pipe, "used": [{"op": k, "count": v, **facts(chip, k)} for k, v in used.items()]}


def modes(chip, name, word):
    """The mode this instruction word picks, spelled as the audit spells it."""
    if fields := facts(chip, name).get("modes"):
        return " ".join(f"{n}={word >> low & (1 << width) - 1}" for n, low, width in fields)
    if name in ("SFPLOAD", "SFPSTORE", "SFPLOADI", "SFPLUT"):
        return f"Mod0={word >> 16 & 15}"
    if name == "SFPENCC":
        return f"Mod1={word & 15} Imm2={word >> 12 & 3}"
    if name == "SFP_STOCH_RND":
        return f"Mod1={word & 7} UseImm5={word >> 3 & 1} RoundingMode={word >> 21 & (1 if chip == 'wh' else 3)}"
    if name == "SFPCONFIG":
        vd = word >> 4 & 15
        return f"Mod1={word & 15} VD={'0-7' if vd < 8 else vd}"
    return f"Mod1={word & 15}"


def facts(chip, name):
    return audit()["chips"].get(chip, {}).get(name, {"state": "unread", "notes": []})


def flag(chip, name, word):
    """What to say beside one instruction, or None when there is nothing to warn about."""
    got = facts(chip, name)
    title = "\n\n".join(n["text"] for n in got["notes"])[:900]
    if got["state"] == "missing":
        return {"level": "no", "text": "Not in ttsim", "title": title}
    if got["state"] == "differs":
        return {"level": "no", "text": "Differs from the docs", "title": title}
    if modes(chip, name, word) in got.get("refused", []):
        return {"level": "no", "text": "ttsim refuses this mode", "title": title}
    if got["state"] == "read" and name not in ("NOP", "SFPNOP"):      # there is nothing in a no-op to get wrong
        return {"level": "quiet", "text": "Not compared", "title": title}
    return None


def mark_early_reads(rows, chip):
    """Flag a Vector Unit instruction that reads a two-cycle result right after it. RISC-V instructions in between don't
    guarantee a gap, since pushed instructions can queue up."""
    last, found = None, []
    for i, r in enumerate(rows):
        if "label" in r:
            last = None                                  # another path may lead here, so say nothing
            continue
        if r["vec"] != "tensix":
            continue
        if r["op"].startswith("SFP"):
            regs = hazards.early(chip, last, (r["op"], r["word"])) if last else []
            if regs:
                names = " and ".join(f"L{n}" for n in regs)
                if chip == "wh":
                    why = f"{last[0]} takes two cycles and Wormhole doesn't wait, so the chip still sees the old {names} here."
                else:
                    why = f"{last[0]} takes two cycles. Blackhole normally waits, but not for this read of {names}, so the value here can't be relied on."
                why += " ttsim uses the new value, so its result can be right when the chip's is wrong. Put an SFPNOP in between."
                r["flag"] = {"level": "no", "text": f"Reads {names} too early", "title": why}
                found.append({"row": i, "line": r["line"], "op": r["op"], "text": why})
        last = (r["op"], r["word"]) if r["op"].startswith("SFP") else None
    return found


# ---------------------------------------------------------------- run

SANDBOX = core.SANDBOX


def image(tmp, name, objects, base, room, sync):
    """Link one core's code at its address in L1."""
    Path(tmp, f"{name}.S").write_text(START.format(name=name, done=DONE + 4 * list(CORES).index(name), sync=SYNC if sync else ""))
    code, err = _clang(tmp, ["-c", f"{name}.S", "-o", f"{name}.start.o"])
    if code:
        raise Refused(err[-300:])
    Path(tmp, f"{name}.ld").write_text(SCRIPT.format(base=base, end=base + room))
    code, _, err = core._call([linker(), "-m", "elf32lriscv", "--no-relax", "--gc-sections", "-e", "_start", "-T", f"{name}.ld", f"{name}.start.o", *objects,
                               "-o", f"{name}.elf"], tmp, 20)
    if code == 0:
        code, _, err = core._call([str(core.LLVM / "llvm-objcopy"), "-O", "binary", f"{name}.elf", f"{name}.bin"], tmp, 20)
    if code:
        if "too large" in err:
            raise Refused(f"{name}() is over the {room >> 10} KB it has for code and constants.")
        wanted = re.search(r"undefined symbol: (\S+)", err)
        raise Refused(f"Nothing here has a function called {wanted[1]}. There is no C library on the tile, and floating-point "
                      "math on the RISC-V cores needs one. Use the Tensix instructions." if wanted else (err.strip().splitlines() or ["The link failed."])[0][:300])
    return [base, f"{name}.bin"]


def simulate(tmp, chip, load, cores, buffers, clocks=20_000_000, timeout=60):
    """One ttsim process, in the sandbox. Returns (result, what ttsim said when it stopped)."""
    shutil.copy(library(chip), Path(tmp, "libttsim.so"))
    shutil.copy(HERE / "driver.py", tmp)
    real = os.path.realpath(tmp)
    Path(tmp, "job.json").write_text(json.dumps({"lib": f"{real}/libttsim.so", "chip": chip, "load": load, "cores": cores, "buffers": buffers, "clocks": clocks}))
    python = os.path.realpath(sys.executable)
    code, out, err = core._call(["/usr/bin/sandbox-exec", "-p", SANDBOX.format(tmp=real), python, "-I", "driver.py", "job.json"], real, timeout)
    if code is None:
        raise Refused(f"The simulation took over {timeout} seconds, so it was stopped.")
    said = error(out + "\n" + err)
    if said:
        return None, said
    if code:
        raise Refused((err.strip().splitlines() or [f"The simulator ended with code {code}."])[-1][:300])
    return json.loads(Path(tmp, "result.json").read_text()), None


KINDS = {"UnsupportedFunctionality": "ttsim doesn't have this. The chip may.", "UnimplementedFunctionality": "ttsim doesn't have this yet. The chip may.",
         "UndefinedBehavior": "Tenstorrent's docs promise nothing for this, so the chip may do anything.",
         "NonContractualBehavior": "Today's chips do something here, but the docs say not to rely on it.",
         "UnpredictableValue": "The value written here could be anything on the chip.", "AssertionFailure": "This is a bug in ttsim.",
         "SystemError": "ttsim couldn't use this computer as it needed to.", "ConfigurationError": "ttsim was set up wrongly."}


def error(text):
    m = re.search(rf"\b({'|'.join(KINDS)})\b:?\s*(.*)", text)
    if not m:
        return None
    where = re.search(r"tensix_(?:decode_|execute_)?([a-z0-9_]+)", m[2])
    op = where[1].upper() if where else None
    return {"kind": m[1], "text": m[2].strip()[:400], "means": KINDS[m[1]], "op": op}


def run(source, chip="bh", flags="-O2", lang="c"):
    if chip not in CHIPS:
        raise Refused("Unknown chip.")
    if not status()["ready"]:
        raise Refused("ttsim isn't set up yet. Run python3 explorer.py tt-setup.")
    p = plan(source)
    ext = "cpp" if lang == "c++" else "c"
    with tempfile.TemporaryDirectory(prefix="ttx-") as tmp:
        body = source + ("\n" if lang == "c" else '\nextern "C" {\n' + "".join(f"void ttx_{c}(void) {{ {c}(); }}\n" for c in p["cores"]) + "}\n")
        Path(tmp, f"kernel.{ext}").write_text(body)
        Path(tmp, "tensix.h").write_text(header(chip))
        code, err = _clang(tmp, [*core.check_flags(flags), *_defines(p), "-ffunction-sections", "-fdata-sections", "-c", f"kernel.{ext}", "-o", "kernel.o"])
        if code:
            found = [x["text"] for x in core._problems(err) if x["level"] == "error"]
            raise Refused(found[0] if found else err[-300:])
        load = [image(tmp, c, ["kernel.o"] + (["--defsym", f"{c}=ttx_{c}"] if lang == "c++" else []), CORES[c], ROOM[c], c != "brisc") for c in p["cores"]]
        for b in p["buffers"]:
            Path(tmp, b["name"] + ".in").write_bytes(b["data"])
            load.append([b["address"], b["name"] + ".in"])
        want = [[b["name"], b["address"], b["bytes"]] for b in p["buffers"]]
        got, said = simulate(tmp, chip, load, p["cores"], want)
        out = {"kind": "simulated", "chip": chip, "error": said, "buffers": []}
        if got:
            out.update(finished=got["finished"], waiting=got["waiting"])
            for b in p["buffers"]:
                raw = Path(tmp, b["name"] + ".out").read_bytes()
                letter, _ = TYPES[b["type"]]
                values = struct.unpack(f"<{b['count']}{letter}", raw)
                before = struct.unpack(f"<{b['count']}{letter}", b["data"])
                out["buffers"].append({"name": b["name"], "type": b["type"], "count": b["count"], "address": b["address"], "out": b["out"], "changed": raw != b["data"],
                                       "values": [v if v == v and abs(v) != float("inf") else str(v) for v in values[:1024]], "raw": raw[:4096].hex(),
                                       "before": [v if v == v and abs(v) != float("inf") else str(v) for v in before[:1024]]})
    return out
