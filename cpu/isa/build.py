"""Builds cpu/isa/data/arm64.json.gz and x86_64.json.gz from the LLVM installed here. Run it after LLVM is updated:

    python3 cpu/isa/build.py                  one to four minutes, most of it compiling every intrinsic
    python3 cpu/isa/riscv.py                  RISC-V's, ten seconds: data/riscv64.json.gz
    python3 cpu/isa/build.py --work DIR       keep each part's result in DIR, so that joining them again takes seconds

Three parts: walk.cpp asks LLVM for every form, its bits and other chips' timing tables; learn.py compiles C and intrinsics; names.py
gives each form its page, extensions and field names. docs/CPU_ATLAS.md says what is in the files and how a better source can be added.
"""
from __future__ import annotations

import argparse
import concurrent.futures
import gzip
import json
import subprocess
import sys
import tempfile
from collections import Counter
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import learn  # noqa: E402

LLVM = Path("/opt/homebrew/opt/llvm")
CHIPS = {      # whose timing tables are kept. LLVM often lends one table to several chips; `same` in the data says which
    "arm64": ["apple-m3", "neoverse-v3", "neoverse-v2", "neoverse-n2", "neoverse-n1", "neoverse-v1", "cortex-a55", "oryon-1"],
    "x86_64": ["sapphirerapids", "icelake-server", "alderlake", "lunarlake", "skylake-avx512", "skylake", "haswell", "znver4", "znver3", "znver2"],
}
ALSO = {"arm64": ["apple-m1", "apple-m2", "apple-m4", "apple-m5"], "x86_64": []}        # other names whose table is worth saying
PARTS = 3


def out(cmd, **kw):
    r = subprocess.run([str(x) for x in cmd], capture_output=True, text=True, **kw)
    if r.returncode:
        raise SystemExit(f"{Path(cmd[0]).name} failed:\n{r.stderr[:2000]}")
    return r.stdout


def compile_walk(work):
    exe = Path(work, "walk")
    if not exe.exists() or exe.stat().st_mtime < (HERE / "walk.cpp").stat().st_mtime:
        # NDEBUG must match how Homebrew built the library, or LLVM's structures have other sizes
        out([LLVM / "bin/clang++", "-O2", "-DNDEBUG", "-std=c++17", "-fno-exceptions", "-fno-rtti", "-w", f"-I{LLVM}/include", HERE / "walk.cpp", f"-L{LLVM}/lib", "-lLLVM", f"-Wl,-rpath,{LLVM}/lib", "-o", exe])
    return exe


def walk(exe, arch):
    with concurrent.futures.ThreadPoolExecutor(PARTS) as pool:
        said = pool.map(lambda i: out([exe, arch, "forms", f"{i}/{PARTS}", *CHIPS[arch]]), range(PARTS))
    forms = [json.loads(x) for part in said for x in part.splitlines()]
    about = [json.loads(x) for x in out([exe, arch, "cpus", *CHIPS[arch], *ALSO[arch]]).splitlines()]
    return {"forms": sorted(forms, key=lambda f: f["op"]), "cpus": [x for x in about if "cpu" in x], "features": {x["feature"]: x["about"] for x in about if "feature" in x}}


def intrinsics(kind):
    fn, arch = {"neon": (learn.neon, "arm64"), "acle": (learn.acle, "arm64"), "sve": (learn.sve, "arm64"), "x86": (learn.x86, "x86_64")}[kind]
    protos, top = fn()
    got, free = learn.compile_all(protos, top, arch, 3)
    return {"got": got, "across": learn.across(free, "x86_64" if arch == "arm64" else "arm64")}


def part(work, name, make):
    f = Path(work, name + ".json")
    if not f.exists():
        f.write_text(json.dumps(make()))
    return json.loads(f.read_text())


def parts(work, say=print):
    exe = compile_walk(work)
    jobs = {"arm64": lambda: walk(exe, "arm64"), "x86_64": lambda: walk(exe, "x86_64"), "plain": learn.plain, **{k: (lambda k=k: intrinsics(k)) for k in ("neon", "acle", "sve", "x86")}}
    with concurrent.futures.ThreadPoolExecutor(2) as pool:            # two at a time: each already runs several compilers
        return dict(zip(jobs, pool.map(lambda k: part(work, k, jobs[k]), jobs)))


def write(path, data):
    """The same bytes for the same data, so a rebuild that changes nothing shows no difference in git."""
    raw = json.dumps(data, separators=(",", ":"), ensure_ascii=False).encode()
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "wb") as f, gzip.GzipFile(filename="", mode="wb", fileobj=f, compresslevel=9, mtime=0) as z:
        z.write(raw)


def signs(forms):
    """Sets one bit of each ARM number field at a time and reads LLVM's operand back. The operand must grow with the bit's place, which proves
    the order of the bits; a top bit that makes it negative marks the field as signed (a fourth entry, 1)."""
    import re
    jobs = [(f, field, i, x) for f in forms for field in f["fields"] if not f["ops"][field[2]].get("class") and len(field[1]) > 1 for i, x in enumerate(reversed(field[1]))]

    def word(f, field, x):
        w = f["word"]
        for y in field[1]:
            w &= ~(1 << y)
        return (w | 1 << x).to_bytes(4, "little").hex()
    text = "\n".join(" ".join("0x" + word(f, field, x)[i:i + 2] for i in range(0, 8, 2)) for f, field, _, x in jobs)
    said = subprocess.run([str(LLVM / "bin/llvm-mc"), "-triple=arm64-apple-macosx13", "-mattr=+all", "--disassemble", "-show-inst", "-show-encoding"], input=text, capture_output=True, text=True).stdout
    got = {}
    for one in re.split(r"(?=\n\t\S)", said):
        m, code = re.search(r"<MCInst #\d+ (\w+)((?:.|\n)*)", one), re.search(r"encoding: \[([^\]]*)\]", one)
        if m and code:
            got[code[1].replace("0x", "").replace(",", "")] = m[1], [x and int(x) for x in re.findall(r"<MCOperand (?:Reg:\S+|Imm:(-?\d+)|Expr.*?)>", m[2])]
    seen = {}
    for f, field, i, x in jobs:
        op, ops = got.get(word(f, field, x), ("", []))
        if op == f["op"] and field[2] < len(ops) and ops[field[2]] != "":
            seen.setdefault(id(field), (f, field, []))[2].append(ops[field[2]])
    for f, field, v in seen.values():
        if len(v) > 1 and v[-1] < 0 and min(v[:-1]) > 0:
            field.append(1)
            v[-1] = -v[-1]
        if v != sorted(v) and v != sorted(v, reverse=True):
            raise SystemExit(f"{f['op']}: the bits of {field[0]} are in the wrong order: {v}")


def ways(forms):
    """LLVM's cost of each of measure.variants on every chip, from llvm-mca, since its tables can hang on the shift: {":plain": {cpu: [latency, each, uops]}}."""
    import measure
    all_ = [(f, v) for f in forms for v in measure.variants(f)]
    for cpu in CHIPS["arm64"]:
        mine = [(f, v) for f, v in all_ if f["timing"].get(cpu)]           # llvm-mca refuses a whole listing over one line it has no entry for
        r = subprocess.run([str(LLVM / "bin/llvm-mca"), "-mtriple=arm64-apple-macosx13", f"-mcpu={cpu}", "-instruction-tables", "-instruction-info", "-iterations=1", "--json"],
                           input="\n".join(v["text"] for _, v in mine), capture_output=True, text=True, check=True)
        for (f, v), x in zip(mine, json.loads(r.stdout)["CodeRegions"][0]["InstructionInfoView"]["InstructionList"], strict=True):
            f.setdefault("ways", {}).setdefault(v["op"][len(f["op"]):], {})[cpu] = [x["Latency"], round(x["RThroughput"], 4), x["NumMicroOpcodes"]]


def join(arch, got):
    import names
    w = got[arch]
    forms = names.finish(arch, w, got)
    if arch == "arm64":
        signs(forms)
        ways(forms)
    # one list of distinct timings, since most forms share theirs with many others
    seen, table = {}, []
    for f in forms:
        f["t"] = {}
        for cpu, t in f.pop("timing").items():
            key = json.dumps(t)
            if key not in seen:
                seen[key] = len(table)
                table.append(t)
            f["t"][cpu] = seen[key]
    by = {c["cpu"]: c for c in w["cpus"]}
    chips = {c: {"table": by[c]["table"], "width": by[c]["width"], "window": by[c]["window"], "same": [x["cpu"] for x in w["cpus"] if x["table"] == by[c]["table"] and x["cpu"] != c]} for c in CHIPS[arch]}
    page = names.pages(forms)
    return {"arch": arch, "llvm": out([LLVM / "bin/llvm-mc", "--version"]).split("version ")[1].split()[0], "chips": chips,
            "features": {k: v for k, v in w["features"].items() if any(k in y.split("+") for f in forms for x in f["ext"] for y in (x if isinstance(x, list) else [x]))}, "timings": table, "pages": page, "forms": forms, **names.c_code(arch, got, {f["op"] for f in forms})}


def main():
    a = argparse.ArgumentParser(description="Build the instruction atlas's data from the installed LLVM.")
    a.add_argument("--work", help="keep each part's result here")
    a = a.parse_args()
    with tempfile.TemporaryDirectory(prefix="isa-build-") as tmp:
        work = a.work or tmp
        got = parts(work)
        for arch in CHIPS:
            data = join(arch, got)
            write(HERE / "data" / f"{arch}.json.gz", data)
            n = Counter("exact" in f and not f["exact"] for f in data["forms"])
            print(f"{arch}: {len(data['forms'])} forms on {len(data['pages'])} pages, {n[True]} of them only reachable from bits; {(HERE / 'data' / f'{arch}.json.gz').stat().st_size // 1024} KB")


if __name__ == "__main__":
    main()
