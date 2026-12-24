"""The AMD GPU explorer's engine: build an OpenCL C or HIP kernel for an AMD GPU with Homebrew's Clang, and read back the assembly by
source line, its registers, memory, wait instructions and how many waves fit.

Nothing of ROCm is needed. AMD's device library isn't here, so include/gpu.h has the work-item functions and the usual maths, made from
Clang's builtins. No number here was measured on a GPU: registers and occupancy are the compiler's own.
"""
from __future__ import annotations

import functools
import re
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path[:0] = [p for p in (str(HERE.parent / "cpu"), str(HERE)) if p not in sys.path]
import core  # noqa: E402

Refused = core.Refused
INCLUDE = HERE / "include"
TRIPLE = "amdgcn-amd-amdhsa"
# `split`: waits are counted per kind of memory (gfx12). `stores`: stores have their own counter (from gfx10).
CHIPS = {
    "gfx90a": {"label": "MI200", "family": "CDNA 2", "stores": False, "split": False},
    "gfx942": {"label": "MI300", "family": "CDNA 3", "stores": False, "split": False},
    "gfx950": {"label": "MI350", "family": "CDNA 4", "stores": False, "split": False},
    "gfx1100": {"label": "RX 7900", "family": "RDNA 3", "stores": True, "split": False},
    "gfx1201": {"label": "RX 9070", "family": "RDNA 4", "stores": True, "split": True},
}
MATHS = {f"-cl-{x}" for x in ("fast-relaxed-math", "finite-math-only", "unsafe-math-optimizations", "no-signed-zeros", "mad-enable", "denorms-are-zero", "fp32-correctly-rounded-divide-sqrt")}
LANGS = {"cl": {"label": "OpenCL C", "file": "kernel.cl"}, "hip": {"label": "HIP", "file": "kernel.hip"}}
KINDS = {"valu": "Vector maths", "trans": "Vector maths, long", "matrix": "Matrix maths", "salu": "Scalar maths", "smem": "Scalar load",
         "vmem": "Global memory", "lds": "Local memory", "scratch": "Scratch memory", "atomic": "Atomic", "wait": "Wait", "sync": "Barrier",
         "branch": "Branch", "other": "Other"}


def status():
    clang = core.LLVM / "clang"
    return {"ready": clang.exists(), "missing": [] if clang.exists() else ["Homebrew's llvm (brew install llvm), because Apple's Clang can't build for AMD GPUs"],
            "clang": version()}


@functools.cache
def version():
    m = re.search(r"\d+\.\d+\.\d+", core._version(core.LLVM / "clang"))
    return m[0] if m else ""


# ---------------------------------------------------------------- the instructions

def base(op):
    """The mnemonic without the encoding it was given."""
    return re.sub(r"_(e32|e64|dpp|dpp8|sdwa|e64_dpp|e64_dpp8)$", "", op)


def kind(op):
    """What an instruction is for, by its name. The key is one of KINDS."""
    op = base(op)
    if op.startswith(("s_waitcnt", "s_wait_", "s_nop", "s_delay_alu", "s_sleep")):
        return "wait"
    if op.startswith("s_barrier") or op.startswith("s_gws") or op.startswith("ds_gws"):
        return "sync"
    if re.match(r"s_(c?branch|setpc|swappc|call|endpgm|rfe|subvector_loop)", op):
        return "branch"
    if re.match(r"s_(load|buffer_load|store|dcache|atc|scratch_load|prefetch|get_pc)", op) and not op.startswith("s_getpc"):
        return "smem"
    if re.match(r"(global|flat|buffer|image)_atomic|ds_(add|sub|rsub|inc|dec|min|max|and|or|xor|mskor|cmpst|cmpstore|condxchg|wrxchg|storexchg|append|consume|pk_add)", op):
        return "atomic"
    if re.match(r"(global|flat|buffer|tbuffer|image)_", op):
        return "vmem"
    if op.startswith("scratch_"):
        return "scratch"
    if op.startswith("ds_"):
        return "lds"
    if re.match(r"v_(mfma|smfmac|mfmac|wmma|swmmac|dot\d|accvgpr)", op):
        return "matrix"
    if re.match(r"v_(p?s_)?(rcp|rsq|sqrt|exp|log|sin|cos)|v_div_|v_\w*_f64|v_mul_(lo|hi)_[iu]32|v_mad_[iu]64", op):
        return "trans"
    if op.startswith("v_"):
        return "valu"
    return "salu" if op.startswith("s_") else "other"


# Which counters an instruction raises, and which a wait instruction lowers. LLVM's AMDGPUUsage, "Memory model", and each wait's name.
def raises(chip, op):
    c, k, o = CHIPS[chip], kind(op), base(op)
    if k == "smem":
        return {"kmcnt" if c["split"] else "lgkmcnt"}
    if k == "lds" or k == "atomic" and o.startswith("ds_"):
        return {"dscnt" if c["split"] else "lgkmcnt"}
    if k in ("vmem", "scratch", "atomic"):
        store = "_store" in o or k == "atomic" and not re.search(r"_(rtn|ret)", o)
        flat = {"dscnt" if c["split"] else "lgkmcnt"} if o.startswith("flat_") else set()
        if c["split"]:
            return {"storecnt" if store else "loadcnt"} | flat
        return {"vscnt" if store and c["stores"] else "vmcnt"} | flat
    return set()


def lowers(op, args):
    """{counter: how many may still be outstanding} of a wait instruction."""
    if op == "s_waitcnt":
        return {k: int(v) for k, v in re.findall(r"(\w+cnt)\((\d+)\)", args)}
    if op == "s_waitcnt_vscnt":
        return {"vscnt": int(args.rsplit(",", 1)[-1].strip(), 0)}
    m = re.match(r"s_wait_(\w+)$", op)
    if m and m[1].endswith("cnt"):
        n, names = int(args.strip() or "0", 0), m[1].split("_")
        if len(names) == 2:                              # s_wait_loadcnt_dscnt: loads above bit 8, local memory below it
            return {names[0]: n >> 8 & 63, names[1]: n & 63}
        return {names[0]: n}
    return {}


def waits(rows, chip):
    """Each wait row's `waits`: the rows whose results it holds the wave for, in the order of the listing. Where a label comes between, other
    paths lead here too, so `also` says that there may be more."""
    out, clear = {}, True                                # counter -> rows still outstanding on the straight path to here
    for i, r in enumerate(rows):
        if "label" in r:
            clear = False
            continue
        op, _, args = r["text"].partition("\t")
        if r["kind"] == "wait":
            low = lowers(op, args)
            held = []
            for c, n in low.items():
                queue = out.get(c, [])
                held += queue[:len(queue) - n] if n else queue
                out[c] = queue[len(queue) - n:] if n and len(queue) > n else [] if not n else queue
            if low:
                r["waits"], r["also"] = sorted(set(held)), not clear
        for c in raises(chip, op):
            out.setdefault(c, []).append(i)
        if op == "s_endpgm" or op.startswith("s_setpc"):
            out, clear = {}, True


# ---------------------------------------------------------------- compile

def command(chip, lang, flags=()):
    """What builds a kernel, without the input and output. gpu.h goes in front, so a kernel needs no include."""
    if lang == "hip":
        how = ["-x", "hip", f"--offload-arch={chip}", "--offload-device-only", "-nogpuinc", "-nogpulib", "-fno-gpu-rdc", "-std=c++17"]
    else:
        how = ["-x", "cl", "-cl-std=CL2.0", "-target", TRIPLE, f"-mcpu={chip}", "-nogpulib",
               "-mllvm", "-amdgpu-internalize-symbols"]     # as Clang does for HIP: a function no kernel calls is dropped
    return [*how, "-I", str(INCLUDE), "-include", "gpu.h", *flags]


def said_command(chip, lang, flags):
    """The command as a person would type it in the repository's folder."""
    return " ".join(["clang", *(x if x != str(INCLUDE) else "amd/include" for x in command(chip, lang, flags))])


def check(source, chip, flags, lang):
    if chip not in CHIPS:
        raise Refused("Unknown GPU.")
    if lang not in LANGS:
        raise Refused("The language must be cl or hip.")
    if len(source) > core.MAX_SOURCE:
        raise Refused("The source is over 200 KB.")
    if not status()["ready"]:
        raise Refused("This needs " + status()["missing"][0] + ".")
    mine = [f for f in flags.split() if lang == "cl" and f in MATHS]
    return [*core.check_flags(" ".join(f for f in flags.split() if f not in mine)), *mine]


def clang(tmp, args, timeout=30):
    code, out, err = core._call([str(core.LLVM / "clang"), *args], tmp, timeout, limit=200_000_000)
    if code is None:
        raise Refused(f"The compiler took over {timeout} seconds, so it was stopped.")
    return code, out, err


def tool(tmp, name, *args):
    code, out, err = core._call([str(core.LLVM / name), *args], tmp, 30)
    if code:
        raise Refused(f"{name} failed: " + (err.strip().splitlines() or ["no reason given"])[-1][:300])
    return out


def build(tmp, source, chip, mine, lang):
    """kernel.s and kernel.o in tmp, from one compile. Returns (exit code, messages)."""
    file = LANGS[lang]["file"]
    Path(tmp, file).write_text(source)
    code, _, err = clang(tmp, [*command(chip, lang, mine), "-g", "-Rpass-analysis=kernel-resource-usage", "-S", file, "-o", "kernel.s"])
    if code == 0:
        code, _, more = clang(tmp, ["-target", TRIPLE, f"-mcpu={chip}", "-c", "kernel.s", "-o", "kernel.o"])
        err += more if code else ""
    return code, err


def compile_kernel(source, chip="gfx942", flags="-O3", lang="cl"):
    """The listing with bytes, and per kernel its registers, memory and occupancy."""
    mine = check(source, chip, flags, lang)
    with tempfile.TemporaryDirectory(prefix="amdx-") as tmp:
        code, err = build(tmp, source, chip, mine, lang)
        out = {"ok": code == 0, "chip": chip, "lang": lang, "command": said_command(chip, lang, mine), "problems": core._problems(err)}
        if code and not out["problems"]:
            out["problems"] = [{"line": 1, "col": 1, "level": "error", "text": (err.strip().splitlines() or ["The build failed."])[-1][:300]}]
        if code == 0:
            asm = Path(tmp, "kernel.s").read_text()
            out.update(listing(asm, chip, LANGS[lang]["file"]))
            place(out["rows"], out["functions"], tool(tmp, "llvm-objdump", "-d", "--no-leading-addr", "kernel.o"))
            meta = metadata(tool(tmp, "llvm-readobj", "--notes", "kernel.o"))
            used = remarks(err)
            wide = next((f for f in mine if f.startswith("-mwavefrontsize64")), "")
            out["kernels"] = [resources(meta[f["name"]], used.get(f["name"], {}), chip, wide, out["rows"][f["start"]:f["end"]])
                              for f in out["functions"] if f["name"] in meta]
            local = set(re.findall(r"^\s*\.amdgpu_lds\s+([^,\s]+)", asm, re.M))     # the linker gives local memory its place
            out["missing"] = [n for n in undefined(tool(tmp, "llvm-nm", "-u", "kernel.o")) if n not in local]
            if not out["kernels"]:
                out["problems"].append({"line": 1, "col": 1, "level": "warning", "text": "There is no kernel here. " + (
                    "Mark a function __global__." if lang == "hip" else "Start a function with the word kernel.")})
    return out


def undefined(text):
    """Functions the kernel calls that nothing here defines. AMD's device library may have them."""
    return sorted(set(re.findall(r"^\s*U\s+(\S+)", text, re.M)))


# ---------------------------------------------------------------- the listing

def listing(asm, chip, file):
    """Rows as the other explorers have them, with each instruction's kind. A line is the nearest one in the person's file: for
    a function of gpu.h that was inlined, the call. Clang writes the way there in the comment after .loc, the nearest first."""
    rows, functions, line, fn, own = [], [], None, None, set()
    called = set(re.findall(r"^\s+s_(?:getpc|add\w*|swappc)\S*\s.*?(__clang_ocl_kern_imp_\w+)", asm, re.M))
    for raw in asm.partition("\t.amdgpu_metadata")[0].splitlines():
        code, _, comment = raw.partition(";")
        bare = code.strip()
        if not bare:
            continue
        m = re.match(r'\.file\s+(\d+)\s+(.*)', bare)
        if m:
            if re.search(rf'"{re.escape(file)}"', m[2]):
                own.add(m[1])
            continue
        m = re.match(r"\.loc\s+(\d+)\s+(\d+)", bare)
        if m:
            outer = re.findall(rf"(?:^|[\s\[/]){re.escape(file)}:(\d+):\d+", comment)
            line = (int(m[2]) or None) if m[1] in own else int(outer[0]) or None if outer else None
            continue
        if re.match(r"\.section|\.data|\.bss|\.rodata", bare):
            if ".text" not in bare:
                fn = None
            continue
        m = re.match(r"^([\w.$]+):$", code.rstrip())
        if m:
            name = m[1]
            if name.startswith((".Lfunc", ".Ltmp", ".Ldebug", ".Lsec")):
                continue
            if not name.startswith(".L"):
                hidden = name.startswith("__clang_ocl_kern_imp_") and name not in called or name.startswith("__hip_cuid")
                fn, line = None if hidden else name, None
                if fn:
                    functions.append({"name": fn, "id": fn, "start": len(rows)})
            elif fn:
                rows.append({"label": name})
            continue
        if fn is None or bare.startswith("."):
            continue
        op, _, args = bare.partition(" ")
        rows.append({"text": op + ("\t" + args.strip() if args.strip() else ""), "op": op, "line": line, "kind": kind(op), "vec": None, "flag": None})
    for i, f in enumerate(functions):
        f["end"] = functions[i + 1]["start"] if i + 1 < len(functions) else len(rows)
    functions = [f for f in functions if f["end"] > f["start"]]
    waits(rows, chip)
    for r in rows:
        if "waits" in r:
            what = [rows[i] for i in r["waits"]]
            names = ", ".join(f"{x['op']} (line {x['line']})" if x["line"] else x["op"] for x in what[:8])
            text = f"waits for {len(what)}" + (" or more" if r["also"] else "") if what else "waits for another path"
            r["flag"] = {"level": "quiet", "text": text, "title": (f"Holds the wave until these are done: {names}." if what else "")
                         + (" A jump leads here too, so work begun on another path counts as well." if r["also"] else "")}
    return {"rows": rows, "functions": functions, "loops": loops(rows)}


def loops(rows):
    """Backward jumps, as [first row, last row], the innermost first."""
    at, out = {r["label"]: i for i, r in enumerate(rows) if "label" in r}, []
    for i, r in enumerate(rows):
        if r.get("kind") == "branch":
            to = at.get(r["text"].rpartition("\t")[2])
            if to is not None and to < i:
                out.append([to, i])
    return sorted(out, key=lambda x: x[1] - x[0])


def place(rows, functions, dump):
    """Each instruction's address and bytes, from the finished object. The disassembler lists the same instructions in the same order."""
    got, name = {}, None
    for line in dump.splitlines():
        m = re.match(r"^(?:[0-9a-f]+ )?<([^>]+)>:$", line)
        if m:
            name = got[m[1]] = []
            continue
        m = re.search(r"// ([0-9A-F]+): ((?:[0-9A-F]{8} ?)+)", line)
        if m and name is not None:
            name.append((int(m[1], 16), m[2].strip(), line.split()[0]))
    for f in functions:
        mine = [r for r in rows[f["start"]:f["end"]] if "text" in r]
        rest, pairs = iter(got.get(f["name"], [])), []
        for r in mine:                                   # s_nop also fills the space before an aligned loop, where the listing has only .p2align
            x = next((x for x in rest if base(x[2]) == base(r["op"]) or x[2] != "s_nop"), None)
            if x is None or base(x[2]) != base(r["op"]):
                break
            pairs.append((r, x))
        if len(pairs) < len(mine) or not mine:
            continue                                     # not the same instructions: say nothing rather than guess
        for r, (address, words, _) in pairs:
            r["address"], r["bytes"] = address, words
        f["bytes"] = mine[-1]["address"] + 4 * len(mine[-1]["bytes"].split()) - mine[0]["address"]


# ---------------------------------------------------------------- registers, memory and occupancy

def metadata(text):
    """{kernel's name: its entry in the code object's own metadata}. The note is YAML; only the flat keys and the arguments are read."""
    out, now, arg = {}, None, None
    for line in text.splitlines():
        m = re.match(r"^(\s*)(- )?\s*(\.\w+):\s*(.*)$", line)
        if not m:
            if re.match(r"^\s*amdhsa\.(target|version)", line):
                now = None
            continue
        depth, key, value = len(m[1]) + (2 if m[2] else 0), m[3][1:], m[4].strip().strip("'")
        if m[2] and depth <= 4:
            now, arg = {"args": []}, None
        if now is None:
            continue
        if m[2] and depth > 4:
            arg = {}
            now["args"].append(arg)
        if depth > 4 and arg is not None:
            arg[key] = value
        elif depth <= 4 and value:
            now[key] = int(value) if re.fullmatch(r"-?\d+", value) else value
            if key == "name":
                out[value] = now
    return out


def remarks(err):
    """{function: {what the compiler says it uses}}, from -Rpass-analysis=kernel-resource-usage."""
    out, now = {}, None
    for m in re.finditer(r"remark:\s+([\w ]+?)(?: \[[\w/]+\])?: (\S+) \[-Rpass-analysis=kernel-resource-usage\]", err):
        if m[1] == "Function Name":
            now = out.setdefault(m[2], {})
        elif now is not None:
            now[m[1]] = int(m[2]) if m[2].isdigit() else m[2]
    return out


@functools.cache
def limits(chip, wide=""):
    """[[most vector registers, waves that fit on a SIMD]], asked of the compiler itself: 64 kernels that each touch a different register."""
    source = "\n".join(f'kernel void v{n}(void) {{ __asm__ volatile("" ::: "v{n - 1}"); }}' for n in range(4, 257, 4))
    with tempfile.TemporaryDirectory(prefix="amdx-") as tmp:
        Path(tmp, "kernel.cl").write_text(source)
        code, _, err = clang(tmp, [*command(chip, "cl", [wide] if wide else []), "-O1", "-Rpass-analysis=kernel-resource-usage", "-S", "kernel.cl", "-o", "kernel.s"])
    if code:
        raise Refused("The compiler didn't answer how many waves fit.")
    out = []
    for name, x in sorted(remarks(err).items(), key=lambda kv: int(kv[0][1:])):
        if out and out[-1][1] == x["Occupancy"]:
            out[-1][0] = int(name[1:])
        else:
            out.append([int(name[1:]), x["Occupancy"]])
    return out


def resources(meta, used, chip, wide, rows):
    """One kernel's use of the machine, in the compiler's own numbers, and what keeps more waves from fitting."""
    table = limits(chip, wide)
    vgprs = meta.get("vgpr_count", 0)
    waves, most = used.get("Occupancy"), table[0][1]
    waves = waves if isinstance(waves, int) else None
    by_registers = next((w for n, w in table if vgprs <= n), table[-1][1])
    fewer = next(([n, w] for n, w in reversed(table) if w > by_registers), None)
    dynamic = meta.get("uses_dynamic_stack") == "true" or str(used.get("Dynamic Stack")) == "True"
    if waves is None or dynamic:
        why = "The compiler can't tell, because the kernel calls a function it can't see."
    elif waves >= most:
        why = "The most there can be."
    elif waves < by_registers:
        why = f"Local memory: {meta.get('group_segment_fixed_size', 0):,} bytes a work-group. The registers alone would let {by_registers} fit."
    else:
        why = f"Vector registers: {vgprs}. With {fewer[0]} or fewer, {fewer[1]} waves fit." if fewer else f"Vector registers: {vgprs}."
    count = {}
    for r in rows:
        if "text" in r:
            count[r["kind"]] = count.get(r["kind"], 0) + 1
    return {"name": meta["name"], "vgprs": meta.get("vgpr_count"), "agprs": meta.get("agpr_count", 0), "sgprs": meta.get("sgpr_count"), "wave": meta.get("wavefront_size"),
            "vgpr_spills": meta.get("vgpr_spill_count", 0), "sgpr_spills": meta.get("sgpr_spill_count", 0), "lds": meta.get("group_segment_fixed_size", 0),
            "scratch": meta.get("private_segment_fixed_size", 0), "kernarg": meta.get("kernarg_segment_size", 0), "group": meta.get("max_flat_workgroup_size"),
            "waves": waves, "most": most, "limited_by": why, "table": table, "dynamic": dynamic, "kinds": count, "args": meta["args"]}
