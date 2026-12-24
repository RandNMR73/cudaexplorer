"""Turns a kernel file into what Vortex runs: compile with clang, place the sections, apply the relocations, and note each instruction's source line.
Homebrew's or a distribution's clang with the riscv32 target is enough; no RISC-V linker or C library is needed."""
from __future__ import annotations

import array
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
BASE, LOW, HIGH, WORDS = 0x10000, 1 << 20, 0xDFF00000, 1 << 19         # as in top.sv
DCR = {"start": 0x10, "entry": 0x12, "arg": 0x14, "block": 0x16, "grid": 0x19, "local": 0x1C, "size": 0x1D, "step": 0x1E}
FLAGS = ["-O2", "-std=c++17", "-ffp-contract=on", "-fno-exceptions", "-fno-rtti", "-fno-threadsafe-statics", "-Wall", "-Wno-unknown-attributes", "-Wno-unused"]
RISCV = ["--target=riscv32-unknown-elf", "-march=rv32imf_zicond", "-mabi=ilp32f", "-mno-relax", "-ffreestanding", "-nostdlib", "-nostdinc++", "-fno-builtin", "-g",
         "-fno-jump-tables", "-fno-asynchronous-unwind-tables", "-mllvm", "-riscv-enable-global-merge=false"]


def tool(name) -> str:
    """An LLVM program with RISC-V in it. Apple's own clang has none."""
    for folder in filter(None, (os.environ.get("LLVM_BIN"), "/opt/homebrew/opt/llvm/bin", "/usr/local/opt/llvm/bin", "/usr/lib/llvm/bin")):
        if os.access(Path(folder) / name, os.X_OK):
            return str(Path(folder) / name)
    found = shutil.which(name)
    if not found:
        raise LookupError(f"Compiling for Vortex needs LLVM's {name}: brew install llvm, or apt install clang llvm. LLVM_BIN can name its folder.")
    return found


def call(cmd, said):
    got = subprocess.run(cmd, capture_output=True, text=True, timeout=120)
    if got.returncode:
        errors = [s for s in got.stderr.splitlines() if "error:" in s] or got.stderr.splitlines()[-6:]
        raise ValueError(f"{said}:\n" + "\n".join(errors[:8]))
    return got.stdout


class Object:
    """The few parts of a 32-bit little-endian ELF object that placing one file needs."""

    def __init__(self, data):
        self.data = data
        offset, = struct.unpack_from("<I", data, 32)
        size, count, names = struct.unpack_from("<HHH", data, 46)
        self.sections = [dict(zip(("name", "type", "flags", "addr", "at", "size", "link", "info", "align", "entry"), struct.unpack_from("<10I", data, offset + i * size)))
                         for i in range(count)]
        for s in self.sections:
            s["name"] = self.text(names, s["name"])
        table = next(i for i, s in enumerate(self.sections) if s["type"] == 2)
        t = self.sections[table]
        self.symbols = []
        for i in range(t["size"] // 16):
            name, value, size, info, _, where = struct.unpack_from("<IIIBBH", data, t["at"] + 16 * i)
            self.symbols.append({"name": self.text(t["link"], name), "value": value, "size": size, "type": info & 15, "in": where})

    def text(self, section, at):
        start = self.sections[section]["at"] + at
        return self.data[start:self.data.index(b"\0", start)].decode()


def place(o: Object):
    """(memory from BASE, address of each section). `.init` first, then code, then data."""
    kept = [i for i, s in enumerate(o.sections) if s["flags"] & 2 and s["size"]]
    kept.sort(key=lambda i: (o.sections[i]["name"] != ".init", not o.sections[i]["flags"] & 4, i))
    at, where = BASE, {}
    for i in kept:
        s = o.sections[i]
        at = -(-at // max(4, s["align"])) * max(4, s["align"])
        where[i], at = at, at + s["size"]
    if at > LOW:
        raise ValueError(f"The program and its arrays need {(at - BASE) >> 10} KiB; this memory has {(LOW - BASE) >> 10}.")
    out = bytearray(at - BASE)
    for i, a in where.items():
        s = o.sections[i]
        if s["type"] != 8:                                              # .bss has nothing in the file
            out[a - BASE:a - BASE + s["size"]] = o.data[s["at"]:s["at"] + s["size"]]
    return out, where


def relocate(o: Object, out, where):
    def value(n):
        s = o.symbols[n]
        if s["in"] == 0xFFF1:
            return s["value"]
        if s["in"] not in where:
            raise ValueError(f"The kernel uses {s['name'] or 'something'}, which isn't in it. There is no C library here: write the loop out."
                             if s["name"] else "A relocation names a section that isn't kept.")
        return where[s["in"]] + s["value"]
    pairs = {}
    todo = []
    for s in o.sections:
        if s["type"] == 4 and s["info"] in where:
            todo += [(where[s["info"]] + a, i & 255, i >> 8, add) for a, i, add in (struct.unpack_from("<IIi", o.data, s["at"] + 12 * k) for k in range(s["size"] // 12))]

    def word(a, new=None):
        if new is None:
            return struct.unpack_from("<I", out, a - BASE)[0]
        struct.pack_into("<I", out, a - BASE, new & 0xFFFFFFFF)

    def upper(a, v):
        word(a, word(a) & 0xFFF | (v + 0x800) & 0xFFFFF000)

    def low_i(a, v):
        word(a, word(a) & 0xFFFFF | (v & 0xFFF) << 20)

    def low_s(a, v):
        word(a, word(a) & 0x1FFF07F | (v & 0xFE0) << 20 | (v & 0x1F) << 7)
    late = []
    for a, kind, sym, add in todo:
        if kind in (43, 51):                                            # ALIGN and RELAX ask nothing of us
            continue
        if kind in (24, 25):                                            # the low half of an address relative to the instruction that has the high half
            late.append((a, kind, value(sym)))
            continue
        v = value(sym) + add
        if kind == 1:
            word(a, v)
        elif kind == 16:
            d = v - a
            word(a, word(a) & 0x1FFF07F | (d >> 12 & 1) << 31 | (d >> 5 & 63) << 25 | (d >> 1 & 15) << 8 | (d >> 11 & 1) << 7)
        elif kind == 17:
            d = v - a
            word(a, word(a) & 0xFFF | (d >> 20 & 1) << 31 | (d >> 1 & 1023) << 21 | (d >> 11 & 1) << 20 | (d >> 12 & 255) << 12)
        elif kind in (18, 19):                                          # a call: auipc and jalr
            upper(a, v - a)
            low_i(a + 4, v - a)
        elif kind == 23:
            upper(a, v - a)
            pairs[a] = v - a
        elif kind == 26:
            upper(a, v)
        elif kind == 27:
            low_i(a, v)
        elif kind == 28:
            low_s(a, v)
        else:
            raise ValueError(f"Relocation {kind} is not handled. Is this a plain kernel?")
    for a, kind, high in late:
        (low_i if kind == 24 else low_s)(a, pairs[high])


CONTROL = {0: "vx_tmc", 1: "vx_wspawn", 2: "vx_split", 3: "vx_join", 4: "vx_barrier", 5: "vx_pred", 6: "vx_barrier (split phase)", 7: "vx_wsync"}


def lines(obj, o, out_image, where, source, folder) -> list:
    """[{pc, line, text}]: each instruction, and the line of the kernel's own file it was written for, seen through inlined headers."""
    shown = call([tool("llvm-objdump"), "-d", "--no-show-raw-insn", obj], "llvm-objdump failed")
    out, section, names = [], None, {s["name"]: i for i, s in enumerate(o.sections)}
    for text in shown.splitlines():
        if m := re.match(r"Disassembly of section (.+):$", text):
            section = names[m[1]]
        elif (m := re.match(r"\s+([0-9a-f]+):\s+(.*)$", text)) and section in where:
            out.append({"in": section, "at": int(m[1], 16), "text": re.sub(r"\s+<[^>]*>$", "", re.sub(r"\s+", " ", m[2])).strip()})
    want = [r for r in out if o.sections[r["in"]]["name"] != ".init"]
    file = folder / "ask"
    file.write_text("".join(f"0x{r['at']:x}\n" for r in want))
    got = json.loads("[" + ",".join(subprocess.run([tool("llvm-symbolizer"), f"--obj={obj}", "--inlines", "--output-style=JSON"], stdin=file.open(), capture_output=True, text=True,
                                                   timeout=60).stdout.splitlines()) + "]")
    line_of = {}
    for r, g in zip(want, got):
        line_of[(r["in"], r["at"])] = next((f["Line"] for f in g.get("Symbol", []) if Path(f["FileName"]).name == source.name and f["Line"]), None)
    named = {}                                                          # the array or function whose address an instruction holds
    for s in o.sections:
        if s["type"] == 4:
            for k in range(s["size"] // 12):
                a, i, _ = struct.unpack_from("<IIi", o.data, s["at"] + 12 * k)
                if i & 255 != 51 and o.symbols[i >> 8]["name"] and not o.symbols[i >> 8]["name"].startswith("."):
                    named[(s["info"], a)] = o.symbols[i >> 8]["name"]
    done = []
    for r in out:
        pc, text = where[r["in"]] + r["at"], r["text"]
        if "unknown" in text:
            raw, = struct.unpack_from("<I", out_image, pc - BASE)
            text = CONTROL.get(raw >> 25, "custom") if raw & 127 == 0x0B else f".word {raw:#x}"
        if name := named.get((r["in"], r["at"])):
            text += f"  # {name}"
        done.append({"pc": pc, "line": line_of.get((r["in"], r["at"])), "text": text})
    return sorted(done, key=lambda r: r["pc"])


def numbers(seed, count, real) -> bytes:
    """Small numbers that are the same every time: 0.5 to 4 in steps of 1/64, or 0 to 255."""
    x, a = seed * 2654435761 & 0xFFFFFFFF | 1, array.array("f" if real else "i")
    for _ in range(count):
        x = (x ^ x << 13) & 0xFFFFFFFF
        x ^= x >> 17
        x = (x ^ x << 5) & 0xFFFFFFFF
        a.append(0.5 + (x >> 8 & 0xFF) * 3.5 / 256 if real else x >> 8 & 0xFF)
    return a.tobytes()


def compiled(path, include) -> dict:
    path = Path(path)
    with tempfile.TemporaryDirectory(prefix="vortex-") as tmp:
        obj = Path(tmp) / "kernel.o"
        call([tool("clang++"), *RISCV, *FLAGS, *(f"-I{p}" for p in include), "-c", str(path), "-o", str(obj)], f"clang could not compile {path.name}")
        o = Object(obj.read_bytes())
        out, where = place(o)
        relocate(o, out, where)
        rows = lines(str(obj), o, out, where, path, Path(tmp))
    symbols = {s["name"]: {"at": where[s["in"]] + s["value"], "size": s["size"], "section": o.sections[s["in"]]["name"]} for s in o.symbols if s["in"] in where and s["name"]}
    if "launch" not in symbols:
        raise ValueError(f"{path.name} doesn't say what to run. End it with LAUNCH(kernel, blocks, threads); kernel.h has an example.")
    entry, blocks, threads, local, together = struct.unpack_from("<5I", out, symbols["launch"]["at"] - BASE)
    if not (1 <= threads <= 16 and blocks >= 1):
        raise ValueError(f"{path.name}: LAUNCH has {blocks} blocks of {threads} threads. This Vortex has 4 warps of 4, so a block has 1 to 16 threads.")
    arrays = {n: s for n, s in symbols.items() if (s["section"] == "out" or s["section"].startswith("in_")) and s["size"]}
    for i, (n, s) in enumerate(sorted(arrays.items())):
        if s["section"] != "out":
            data = numbers(i + 1, s["size"] // 4, s["section"] == "in_float")
            out[s["at"] - BASE:s["at"] - BASE + len(data)] = data
    name = next((s["name"] for s in o.symbols if s["type"] == 2 and s["in"] in where and where[s["in"]] + s["value"] == entry), "kernel")
    return {"image": bytes(out), "rows": rows, "entry": entry, "start": symbols["_start"]["at"], "blocks": blocks, "threads": threads, "local": local,
            "together": bool(together), "arrays": arrays, "function": name}


def registers(p) -> list:
    """The launch as writes to Vortex's device registers, as its own driver does them."""
    writes = [(DCR["start"], p["start"]), (DCR["entry"], p["entry"]), (DCR["arg"], 0), (DCR["local"], p["local"]), (DCR["size"], p["threads"])]
    for i in range(3):
        writes += [(DCR["block"] + i, p["threads"] if not i else 1), (DCR["grid"] + i, p["blocks"] if not i else 1), (DCR["step"] + i, 4 if not i else 0)]
    return [len(writes), *(x for w in writes for x in w)]


def reference(path, p) -> dict:
    """What each array should hold afterwards: the same file compiled for this computer, its threads run one after another."""
    path, names = Path(path).resolve(), sorted(p["arrays"])
    size = {n: p["arrays"][n]["size"] for n in names}
    with tempfile.TemporaryDirectory(prefix="vortex-") as tmp:
        tmp = Path(tmp)
        (tmp / "in").write_bytes(b"".join(array_of(p["image"], p["arrays"][n]) for n in names))
        (tmp / "main.cpp").write_text(f'#include "{path}"\n#include <cstdio>\nuint32_t the_block, the_thread, the_threads;\nint main(int, char** argv) {{\n  FILE* f = fopen(argv[1], "rb");\n'
                                      + "".join(f"  if (fread({n}, 1, {size[n]}, f) != {size[n]}) return 1;\n" for n in names)
                                      + "  the_threads = launch.threads;\n  for (the_block = 0; the_block < launch.blocks; the_block++)\n"
                                        "    for (the_thread = 0; the_thread < the_threads; the_thread++) launch.entry();\n  f = fopen(argv[2], \"wb\");\n"
                                      + "".join(f"  fwrite({n}, 1, {size[n]}, f);\n" for n in names) + "  return fclose(f);\n}\n")
        call([host(), *FLAGS, f"-I{HERE}", str(tmp / "main.cpp"), "-o", str(tmp / "ref")], f"{path.name} could not be compiled for this computer, to check the answer")
        call([str(tmp / "ref"), str(tmp / "in"), str(tmp / "out")], f"{path.name} failed on this computer")
        data, at, got = (tmp / "out").read_bytes(), 0, {}
    for n in names:
        got[n] = data[at:at + size[n]]
        at += size[n]
    return got


def host() -> str:
    return shutil.which("clang++") or shutil.which("c++") or tool("clang++")


def array_of(memory, a, base=BASE) -> bytes:
    return bytes(memory[a["at"] - base:a["at"] - base + a["size"]])
