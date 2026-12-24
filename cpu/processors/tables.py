"""Works out which timing table LLVM really uses for every chip here, and what each x86 runner has, and writes tables.json.

    python3 cpu/processors/tables.py            after LLVM was updated or a chip was added (seconds)
    python3 cpu/processors/tables.py --check    say what would change, and write nothing

The tables come from the installed LLVM library itself: tables.cpp asks it for each chip's model and compares addresses, so two chips share
a table exactly when LLVM gives them the same one. Bochs says what its models have when it starts. Rosetta 2 says what it has to a program
that runs in it.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
LLVM = Path("/opt/homebrew/opt/llvm")
TRIPLES = {"x86_64": "x86_64-linux-gnu", "arm64": "aarch64-linux-gnu", "riscv64": "riscv64-unknown-elf"}
# Bochs's and Rosetta's words for what the atlas calls something else. What is left out needs no saying: those match already, or no compiler uses them.
BOCHS = {"sse4_1": "sse4.1", "sse4_2": "sse4.2", "bmi1": "bmi", "avx_f16c": "f16c", "avx_fma": "fma", "avx_vnni": "avxvnni", "avx512": "avx512f", "avx512ifma52": "avx512ifma",
         "avx512vpopcnt": "avx512vpopcntdq", "avx_ifma": "avxifma", "avx_vnni_int8": "avxvnniint8", "avx_vnni_int16": "avxvnniint16", "avx_ne_convert": "avxneconvert",
         "cmpxhg16b": "cx16", "avx512vp2intersect": "avx512vp2intersect", "lm_lahf_sahf": "sahf", "fxsr": "fxsr", "rdrand": "rdrnd"}
CPUID = {(1, "c"): {0: "sse3", 1: "pclmul", 9: "ssse3", 12: "fma", 13: "cx16", 19: "sse4.1", 20: "sse4.2", 22: "movbe", 23: "popcnt", 25: "aes", 26: "xsave", 28: "avx", 29: "f16c", 30: "rdrnd"},
         (1, "d"): {25: "sse", 26: "sse2"},
         (7, "b"): {0: "fsgsbase", 3: "bmi", 5: "avx2", 8: "bmi2", 16: "avx512f", 18: "rdseed", 19: "adx", 23: "clflushopt", 24: "clwb", 29: "sha"},
         (7, "c"): {8: "gfni", 9: "vaes", 10: "vpclmulqdq", 22: "rdpid"}, (0x80000001, "c"): {0: "sahf", 5: "lzcnt", 6: "sse4a", 8: "prfchw"}, (0x80000001, "d"): {27: "rdtscp"}}
ALWAYS = ["cmov", "crc32", "cx8", "fxsr", "mmx", "x87"]        # every 64-bit x86 processor with SSE4.2 has these


def chips():
    return [c for f in ("amd", "intel", "arm", "riscv") for c in json.loads((HERE / f"{f}.json").read_text())["chips"]]


def llvm():
    """{arch: [what tables.cpp said of each chip]} and LLVM's version."""
    with tempfile.TemporaryDirectory() as tmp:
        exe = Path(tmp, "tables")
        # NDEBUG must match how Homebrew built the library, or LLVM's structures have other sizes
        subprocess.run([LLVM / "bin/clang++", "-O1", "-DNDEBUG", "-std=c++17", "-fno-exceptions", "-fno-rtti", "-w", f"-I{LLVM}/include", HERE / "tables.cpp",
                        f"-L{LLVM}/lib", "-lLLVM", f"-Wl,-rpath,{LLVM}/lib", "-o", exe], check=True)
        got = {}
        for arch, triple in TRIPLES.items():
            more = sorted({c["cpu"] for c in chips() if c["arch"] == arch} | ({"apple-m3"} if arch == "arm64" else set()))
            said = subprocess.run([exe, triple, *more], capture_output=True, text=True, check=True).stdout
            got[arch] = {x["cpu"]: x for x in map(json.loads, said.splitlines())}
    version = subprocess.run([LLVM / "bin/llvm-config", "--version"], capture_output=True, text=True, check=True).stdout.strip()
    return got, version


def table_of(arch, said, names):
    """(the chip a table was written for, its name) by the start of its port names, longest first."""
    if not said["timed"]:
        return None, None
    ports = said["ports"]
    for start in sorted(names[arch], key=len, reverse=True):
        if any(p.startswith(start) for p in ports):
            return names[arch][start]["cpu"], names[arch][start]["name"]
    raise SystemExit(f"{said['cpu']} uses a table whose ports are {', '.join(ports[:3])}, and names.json doesn't say whose that is. Add it.")


def bochs(model):
    """The instruction sets Bochs says a model has."""
    exe = Path("/opt/homebrew/opt/bochs")
    with tempfile.TemporaryDirectory() as tmp:
        log = Path(tmp, "log")
        Path(tmp, "rc").write_text(f"cpu: model={model}\nmegs: 32\nromimage: file={exe}/share/bochs/BIOS-bochs-latest\nvgaromimage: file={exe}/share/bochs/VGABIOS-lgpl-latest.bin\n"
                                   f"display_library: nogui\nlog: {log}\n")
        p = subprocess.Popen([exe / "bin/bochs", "-q", "-f", "rc"], cwd=tmp, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            for _ in range(100):
                time.sleep(.1)
                text = log.read_text(errors="replace") if log.exists() else ""
                if "Features supported" in text and "VBIOS" in text or p.poll() is not None:
                    break
        finally:
            p.kill()
            p.wait()
    said = re.findall(r"\t\t(\S+)", text)
    if not said:
        raise SystemExit(f"Bochs didn't say what its {model} has.")
    leaf = re.search(r"CPUID\[0x00000007\]: \w+ (\w+)", text)
    out = {BOCHS.get(x, x) for x in said} | set(ALWAYS)
    if int(leaf[1], 16) >> 31 & 1:                  # it has AVX512VL without a word for it
        out.add("avx512vl")
    if "aes_pclmulqdq" in out:
        out |= {"aes", "pclmul"}
    if "vaes_vpclmulqdq" in out:
        out |= {"vaes", "vpclmulqdq"}
    return sorted(out)


def rosetta():
    """What the CPUID instruction says inside Rosetta 2. It keeps AVX to itself unless asked, though it runs it either way."""
    with tempfile.TemporaryDirectory() as tmp:
        Path(tmp, "a.c").write_text("""#include <cpuid.h>
#include <stdio.h>
int main(void) { unsigned l[] = {1, 7, 0x80000001}, r[4]; for (int i = 0; i < 3; i++) { __cpuid_count(l[i], 0, r[0], r[1], r[2], r[3]); printf("%u %u %u %u\\n", l[i], r[1], r[2], r[3]); } }""")
        subprocess.run(["/usr/bin/clang", "-arch", "x86_64", "a.c", "-o", "a"], cwd=tmp, check=True)
        try:
            said = subprocess.run([Path(tmp, "a")], env=os.environ | {"ROSETTA_ADVERTISE_AVX": "1"}, capture_output=True, text=True).stdout
        except OSError:                     # Rosetta 2 isn't installed
            return []
    regs = {(int(n), k): int(v) for n, *rest in map(str.split, said.splitlines()) for k, v in zip("bcd", rest)}
    return sorted({name for at, bits in CPUID.items() for bit, name in bits.items() if regs.get(at, 0) >> bit & 1} | set(ALWAYS)) if regs else []


def make():
    names, (said, version) = json.loads((HERE / "names.json").read_text()), llvm()
    out = {"about": "Made by tables.py from the installed LLVM, Bochs and Rosetta 2. Don't edit it.", "llvm": version, "chips": {}, "has": {}}
    want = [(c["arch"], c["cpu"]) for c in chips()] + [("arm64", "apple-m3")]
    for arch, cpu in dict.fromkeys(want):
        x = said[arch][cpu]
        owner, name = table_of(arch, x, names)
        if owner and said[arch][owner]["table"] != x["table"]:
            raise SystemExit(f"names.json says {cpu}'s table is {owner}'s, but LLVM gives {owner} another one.")
        out["chips"].setdefault(arch, {})[cpu] = {"table": name, "of": owner, "ports": x["ports"][:3], "same": sorted(k for k, v in said[arch].items() if v["table"] == x["table"] and k != cpu) if owner else [], "has": x["has"]}
    for k, r in json.loads((HERE / "runners.json").read_text())["runners"].items():
        if r["arch"] == "x86_64":
            out["has"][k] = bochs(r["cpu"]) if r.get("tool") == "bochs" else rosetta()
    return out


def main():
    new, file = make(), HERE / "tables.json"
    old = json.loads(file.read_text()) if file.exists() else {}
    for arch, d in new["chips"].items():
        for cpu, x in d.items():
            was = old.get("chips", {}).get(arch, {}).get(cpu, {}).get("table", "nothing")
            if was != x["table"]:
                print(f"{cpu}: {was} -> {x['table'] or 'no table'}")
    if "--check" in sys.argv:
        return 0 if new == old else 1
    lines = json.dumps(new, indent=1, sort_keys=True)
    file.write_text(re.sub(r"\[\s+([^\[\]{}]*?)\s+\]", lambda m: "[" + re.sub(r"\s*\n\s*", " ", m[1]) + "]", lines) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
