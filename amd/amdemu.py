"""Run a kernel in rocjitsu, AMD's emulator: what it writes, and how often each instruction ran, with how many lanes and which memory.

Nothing here says how long anything takes. AMD writes of rocjitsu that it "makes no prediction of hardware latency", so no cycle or time is shown.
rocjitsu is not part of this repository: `python3 explorer.py amd-setup` fetches it at one commit and builds the part that is needed.
"""
from __future__ import annotations

import array
import functools
import json
import os
import random
import re
import shutil
import struct
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.append(str(HERE))
import amdcore  # noqa: E402

core, Refused = amdcore.core, amdcore.Refused
REPO, COMMIT = "https://github.com/ROCm/rocm-systems.git", "d116b53ef37034fb1f4340c2cc75e7f3497a86af"
PARTS = ("emulation/rocjitsu", "runtimes/api-headers")
# rocjitsu's name for the family, and one compute unit as in rocjitsu's own description of each card
CHIPS = {"gfx90a": ("cdna2", 104, 512, 64), "gfx942": ("cdna3", 104, 512, 64), "gfx950": ("cdna4", 104, 512, 160), "gfx1100": ("rdna3", 106, 256, 64), "gfx1201": ("rdna4", 128, 256, 64)}
UNITS = 4               # compute units in the pretend card. Results don't depend on it, and there are no times that could
LINE = 128              # bytes; the same as in emu/run.cpp
FIRST, APART, KERNARG = 1 << 32, 1 << 26, 1 << 28
MAX_BUFFER, LIMIT = 1 << 25, 20_000_000
TYPES = {"char": "b", "uchar": "B", "unsigned char": "B", "signed char": "b", "bool": "B", "short": "h", "ushort": "H", "unsigned short": "H", "int": "i", "uint": "I", "unsigned int": "I",
         "unsigned": "I", "long": "q", "ulong": "Q", "unsigned long": "Q", "long long": "q", "size_t": "Q", "float": "f", "double": "d",
         **{f"{k}{n}{t}": c for t in ("", "_t") for k, cs in (("int", "bhiq"), ("uint", "BHIQ")) for n, c in zip((8, 16, 32, 64), cs)},          # C and C++
         **{f"{k}{n}": c for k, cs in (("i", "bhiq"), ("u", "BHIQ")) for n, c in zip((8, 16, 32, 64), cs)}, "isize": "q", "usize": "Q", "f32": "f", "f64": "d"}


def home():
    return Path(os.environ.get("KERNEL_EXPLORER_ROCJITSU") or Path.home() / ".cache/kernel-explorer/rocjitsu")


def driver():
    return home() / "build/kx/kxrun"


def missing():
    """What a run still needs, in words, or an empty list."""
    out = list(amdcore.status()["missing"])
    if not driver().exists():
        out.append("AMD's emulator: python3 explorer.py amd-setup")
    if not linker():
        out.append("ld.lld (it comes with Rust, or brew install lld)")
    return out


@functools.cache
def linker():
    for path in (core.LLVM / "ld.lld", shutil.which("ld.lld", path="/opt/homebrew/bin:/usr/local/bin:/usr/bin")):
        if path and Path(path).exists():
            return str(path)
    rustc = shutil.which("rustc", path=f"/opt/homebrew/bin:{Path.home()}/.cargo/bin:/usr/local/bin:/usr/bin")
    if rustc:
        root = subprocess.run([rustc, "--print", "sysroot"], capture_output=True, text=True).stdout.strip()
        return next((str(p) for p in Path(root).glob("lib/rustlib/*/bin/gcc-ld/ld.lld")), None)
    return None


# ---------------------------------------------------------------- getting the emulator

def setup(say=print, jobs=2):
    """Fetch rocjitsu at the pinned commit and build our driver with it. Nothing is installed; it all stays in home()."""
    where, tools = home(), {t: shutil.which(t, path="/opt/homebrew/bin:/usr/local/bin:/usr/bin") for t in ("git", "cmake", "ninja")}
    gone = [t for t, p in tools.items() if not p]
    if gone:
        raise Refused(f"Building the emulator needs {', '.join(gone)}.")
    if shutil.disk_usage(Path.home()).free < 5_000_000_000:
        raise Refused("Building the emulator needs 5 GB free, to be safe.")
    src, git = where / "src", lambda *a: subprocess.run([tools["git"], "-C", str(where / "src"), *a], check=True, capture_output=True, text=True).stdout.strip()
    if not (src / PARTS[0] / "CMakeLists.txt").exists():
        say(f"Fetching rocjitsu from GitHub at {COMMIT[:12]} (about 25 MB)")
        src.mkdir(parents=True, exist_ok=True)
        git("init", "-q")
        git("config", "core.sparseCheckout", "true")
        git("sparse-checkout", "set", *PARTS)
        git("fetch", "-q", "--depth", "1", "--filter=blob:none", REPO, COMMIT)
        git("checkout", "-q", "FETCH_HEAD")
    if git("rev-parse", "HEAD") != COMMIT:
        raise Refused(f"{src} isn't at {COMMIT[:12]}, the commit this explorer was checked with. Nothing was built.")
    shutil.copytree(HERE / "emu", where / "driver", dirs_exist_ok=True)
    patch = HERE / "emu/rocjitsu.patch"
    if not git("diff", "--stat"):
        git("apply", str(patch))
    elif git("diff").strip() != patch.read_text().strip():
        raise Refused(f"{src} has other changes than amd/emu/rocjitsu.patch. Nothing was built.")
    mac = [f"-DCMAKE_CXX_FLAGS=-include {where}/driver/mac/compat.h -I{where}/driver/mac"] if sys.platform == "darwin" else []
    say(f"Building it, with {jobs} jobs at low priority. About 540 files, 20 minutes or more")
    with open(where / "build.log", "w") as log:
        for step in ([tools["cmake"], "-G", "Ninja", "-S", str(src / PARTS[0]), "-B", str(where / "build"), "-DCMAKE_BUILD_TYPE=Release", "-DCMAKE_CXX_FLAGS_RELEASE=-O1 -DNDEBUG",
                      "-DBUILD_TESTING=OFF", "-DROCJITSU_ENABLE_INTERPOSER=OFF", "-DRJ_ENABLE_HOST_FAULT_RECOVERY=OFF", f"-DKX_DRIVER={where}/driver",
                      f"-DCMAKE_C_COMPILER={core.LLVM}/clang", f"-DCMAKE_CXX_COMPILER={core.LLVM}/clang++", "-DCMAKE_PREFIX_PATH=/opt/homebrew/opt/zstd", *mac],
                     [tools["ninja"], "-C", str(where / "build"), "-j", str(jobs), "kxrun"]):
            if subprocess.run(["nice", "-n", "15", *step], stdout=log, stderr=log).returncode:
                raise Refused(f"rocjitsu didn't build. The reason is in {where / 'build.log'}")
    say("Ready")


def chip_config(chip):
    """A small card of this kind, in rocjitsu's own format: one shader engine with a few compute units."""
    arch, sgprs, vgprs, lds = CHIPS[chip]
    cu = {"name": f"cu[0:{UNITS}]", "type": "compute_unit", "config": [{"key": k, "value": str(v)} for k, v in (("num_wf_slots", 32), ("sgprs_per_wf", sgprs), ("vgprs_per_wf", vgprs), ("lds_size_kb", lds))]}
    links = [x for i in range(UNITS) for x in ({"src": f"xcd0.cp.req_{i}", "dst": f"xcd0.se0.cu{i}.cpl", "latency": 1, "weight": 2},
                                               {"src": f"xcd0.se0.cu{i}.req", "dst": f"xcd0.l2.cpl_{i}", "latency": 1, "weight": 10})]
    return {"config_version": 1, "max_ticks": 0, "exec_mode": "functional", "num_threads": 1, "vm": {"arch": arch, "target": chip},
            "topology": {"root": {"name": "soc", "type": "soc", "children": [{"name": "vram", "type": "gpu_memory"}, {"name": "xcd0", "type": "xcd", "children": [
                {"name": "l2", "type": "l2_cache"}, {"name": "cp", "type": "command_processor"}, {"name": "se0", "type": "shader_engine", "children": [cu]}]}]}, "links": links}}


# ---------------------------------------------------------------- the kernel's arguments

def signature(source, kernel):
    """[(type, name)] of a kernel, read from its source, because HIP's metadata has no types."""
    m = re.search(rf"\b{re.escape(kernel)}\s*\(([^)]*)\)", re.sub(r"//[^\n]*|/\*.*?\*/", " ", source, flags=re.S))
    out = []
    for part in (m[1].split(",") if m and m[1].strip() else []):
        words = re.sub(r"\b(__?global|__?local|__?constant|const|restrict|__restrict(__)?|volatile)\b", " ", part)
        name = re.search(r"(\w+)\s*(\[\s*\])?\s*$", words)
        out.append((" ".join(words[:name.start()].replace("*", " * ").split()) + ("*" if name[2] else "") if name else "", name[1] if name else ""))
    return out


def element(said):
    """(struct letter, how many together) of a type, such as float4* -> ('f', 4). Bytes when it is a type of the kernel's own."""
    said = re.sub(r"\b(const|volatile|__restrict(__)?|restrict|mut|__(global|local|constant|private))\b|[&()]", " ", said)
    said = " ".join(said.replace("*", " * ").split())
    if said.replace("*", "").strip() in TYPES:                    # first, because the 32 of f32 isn't a count
        return TYPES[said.replace("*", "").strip()], 1
    m = re.fullmatch(r"(.*?)(2|3|4|8|16)?\s*\**", said.strip().replace(" *", "*"))
    letter = TYPES.get(m[1].strip()) if m else None
    return (letter, int(m[2] or 1)) if letter else ("B", 1)


def plan(meta, source, inputs, extra_group=0):
    """What to put in memory: the sizes of the run, each argument with its value, and the bytes the kernel's arguments take."""
    inputs, told = dict(inputs), signature(source, meta["name"])
    want = [int(x) for x in meta.get("reqd_workgroup_size", [])] or None
    seen = [a for a in meta["args"] if not a.get("value_kind", "").startswith("hidden_")]
    names = [(a.get("name") or (told[i][1] if len(told) == len(seen) else "") or f"arg{i}").split(".")[0] for i, a in enumerate(seen)]

    def three(key, usual):
        if key not in inputs or key in names:
            return list(usual)
        parts = re.split(r"[x,]", str(inputs.pop(key)))
        if not all(p.strip().isdigit() and 0 < int(p) < 1 << 31 for p in parts) or len(parts) > 3:
            raise Refused(f"{key} is one to three numbers, such as 1024 or 64x64.")
        return [int(p) for p in parts] + [1] * (3 - len(parts))
    group = three("group", want or (64, 1, 1))
    if want and group != want:
        raise Refused(f"This kernel is built for groups of {'x'.join(map(str, want))}.")
    if group[0] * group[1] * group[2] > int(meta.get("max_flat_workgroup_size", 256)):
        raise Refused(f"A group can have at most {meta.get('max_flat_workgroup_size', 256)} work-items here.")
    grid = three("grid", [group[0] * (16 if group[1] == 1 else 4), group[1] * (4 if group[1] > 1 else 1), group[2]])
    args, kernarg, notes, at, local = [], bytearray(int(meta.get("kernarg_segment_size", 0))), [], FIRST, int(meta.get("group_segment_fixed_size", 0))
    for i, a in enumerate(seen):
        name, kind, offset, size = names[i], a.get("value_kind"), int(a["offset"]), int(a["size"])
        said = a.get("type_name", "").strip("'") or (told[i][0] if len(told) == len(seen) else "")
        letter, lanes = element(said)
        given = inputs.pop(name, None)
        if isinstance(given, str) and ":" in given:                     # f32:1024, for a file without debug information
            said, _, given = given.partition(":")
            letter, lanes = element(said)
            if letter == "B" and TYPES.get(said.strip()) != "B":
                raise Refused(f"{said} isn't a type. Use one such as f32, i32 or u8, then a colon and the length.")
        if not said and kind == "by_value" and size in (4, 8):          # no debug information: go by how the number was written
            letter = ("f" if size == 4 else "d") if "." in str(given) else "I" if size == 4 else "Q"
            notes.append(f"The file doesn't say what {name} is, so it is taken as a {'fraction' if letter in 'fd' else 'whole number'} of {size} bytes. Write 2.0 for a fraction.")
        elif not said and kind == "global_buffer" and letter == "B":
            notes.append(f"The file doesn't say what {name} points to, so its length is in bytes and its contents are bytes under 256.")
        if isinstance(given, str):
            try:
                given = int(given, 0) if letter not in "fd" else float(given)
            except ValueError:
                raise Refused(f"{name} is a number, or for a pointer how many elements it has.") from None
        arg = {"name": name, "type": said, "kind": "value", "generated": given is None}
        if kind in ("global_buffer", "dynamic_shared_pointer"):
            each = struct.calcsize(letter) * (4 if lanes == 3 else lanes)
            most = 1 << 16 if kind == "dynamic_shared_pointer" else MAX_BUFFER
            count = int(given) if given is not None else (4096 if kind == "dynamic_shared_pointer" else 1 << 22) // each
            if not 0 < count * each <= most:
                raise Refused(f"{name} can have 1 to {most // each:,} elements.")
            arg.update(count=count, bytes=count * each, letter=letter)
            if kind == "global_buffer":
                arg.update(kind="buffer", at=at, constant=a.get("actual_access") == "read_only")
                at += max(APART, arg["bytes"] + APART // 2 & -APART)
            else:
                local = local + 15 & -16
                arg.update(kind="local", at=local)
                local += arg["bytes"]
            struct.pack_into("<Q" if size == 8 else "<I", kernarg, offset, arg["at"])
        elif kind == "by_value" and struct.calcsize(letter) * (4 if lanes == 3 else lanes) == size:
            arg["value"] = given if given is not None else 1.5 if letter in "fd" else 65535 if "mask" in name and size > 2 else 64
            for k in range(lanes):
                try:
                    struct.pack_into("<" + letter, kernarg, offset + k * struct.calcsize(letter), arg["value"] if letter in "fd" else int(arg["value"]))
                except struct.error:
                    raise Refused(f"{name} doesn't fit in {said}.") from None
        elif kind == "by_value":
            arg["value"] = None
            notes.append(f"{name} is {size} bytes of a type this can't fill, so it is all zeros.")
        else:
            raise Refused(f"{name} is a {str(kind).replace('_', ' ')}, which can't be made here.")
        args.append(arg)
    if inputs:
        raise Refused(f"There is no argument called {', '.join(inputs)}. There is {', '.join([*names, 'grid', 'group'])}.")
    hidden = {}
    for i, axis in enumerate("xyz"):
        hidden.update({f"hidden_block_count_{axis}": grid[i] // group[i], f"hidden_group_size_{axis}": group[i], f"hidden_remainder_{axis}": grid[i] % group[i]})
    dims = 3 if grid[2] > 1 else 2 if grid[1] > 1 else 1
    hidden["hidden_grid_dims"] = dims
    for a in meta["args"]:
        if a.get("value_kind") in hidden:
            struct.pack_into({2: "<H", 4: "<I", 8: "<Q"}[int(a["size"])], kernarg, int(a["offset"]), hidden[a["value_kind"]])
    return {"grid": grid, "group": group, "dims": dims, "args": args, "kernarg": bytes(kernarg), "group_bytes": local, "notes": notes}


def contents(arg, seed):
    """Made-up contents: numbers from 0 to 1, or whole numbers under 256. The same every time."""
    rnd, n = random.Random(seed), arg["bytes"] // struct.calcsize(arg["letter"])
    block = [rnd.random() for _ in range(4096)] if arg["letter"] in "fd" else [rnd.randrange(128 if arg["letter"] == "b" else 256) for _ in range(4096)]
    return (array.array(arg["letter"], block) * (n // 4096 + 1))[:n].tobytes()


# ---------------------------------------------------------------- a run

def run(source, chip="gfx942", flags="-O3", lang="cl", kernel=None, inputs=None, data=None, keep=False, limit=LIMIT, trace=None):
    """Build, link and run one kernel. `data` gives a buffer's own bytes by name; `keep` returns every buffer's bytes afterwards.
    `trace`, (steps, addresses), also returns that many of each one by one, for amdtrace."""
    mine = amdcore.check(source, chip, flags, lang)
    gone = missing()
    if gone:
        raise Refused("To run a kernel this needs " + " and ".join(gone) + ".")
    built = amdcore.compile_kernel(source, chip, flags, lang)
    if not built["ok"]:
        raise Refused("\n".join(f"line {p['line']}: {p['text']}" for p in built["problems"] if p["level"] == "error") or "The build failed.")
    if built["missing"]:
        raise Refused(f"The kernel calls {', '.join(built['missing'])}, which nothing here defines, so it can't be linked.")
    named = [k["name"] for k in built["kernels"]]
    kernel = kernel or (named[0] if named else None)
    if kernel not in named:
        raise Refused(f"There is no kernel called {kernel}. There is {', '.join(named)}." if named else "There is no kernel here.")
    function = next(f for f in built["functions"] if f["name"] == kernel)
    if not all("address" in r for r in built["rows"][function["start"]:function["end"]] if "text" in r):
        raise Refused("The listing and the finished code don't line up, so counts couldn't be put beside the instructions.")
    with tempfile.TemporaryDirectory(prefix="amdx-run-") as tmp:
        code, err = amdcore.build(tmp, source, chip, [*mine, *(["-cl-kernel-arg-info"] if lang == "cl" else [])], lang)
        done = subprocess.run([linker(), "-shared", "kernel.o", "-o", "kernel.so"], cwd=tmp, capture_output=True, text=True, timeout=30)
        if code or done.returncode:
            raise Refused("The kernel didn't link: " + ((done.stderr or err).strip().splitlines() or ["no reason given"])[-1][:300])
        note = amdcore.tool(tmp, "llvm-readobj", "--notes", "kernel.o")
        return execute(tmp, note, amdcore.metadata(note)[kernel], built, chip, kernel, source, inputs, data, keep, limit, trace)


def run_object(obj, kernel, inputs=None, data=None, keep=False, limit=LIMIT, trace=None):
    """Run one kernel of a code object that amdobj read, in any language."""
    gone = missing()
    if gone:
        raise Refused("To run a kernel this needs " + " and ".join(gone) + ".")
    if obj["chip"] not in CHIPS:
        raise Refused(f"This is built for {obj['chip']}, and the emulator here can be {', '.join(CHIPS)}. Build it for one of those.")
    if obj["built"]["missing"]:
        raise Refused(f"The code calls {', '.join(obj['built']['missing'][:8])}, which isn't in the file, so it can't run. Link it with the library that has it, as its own build does.")
    with tempfile.TemporaryDirectory(prefix="amdx-run-") as tmp:
        Path(tmp, "kernel.so").write_bytes(obj["elf"])
        return execute(tmp, obj["note"], obj["meta"][kernel], obj["built"], obj["chip"], kernel, "", inputs, data, keep, limit, trace)


def execute(tmp, note, meta, built, chip, kernel, source, inputs, data, keep, limit, trace=None):
    """Run kernel.so in tmp: lay out its memory, hand it to the emulator and read back what it did."""
    function = next(f for f in built["functions"] if f["name"] == kernel)
    rows = built["rows"][function["start"]:function["end"]]
    want = re.search(rf"\.name:\s+{re.escape(kernel)}\n(?:(?!\.name:).)*?\.reqd_workgroup_size:\s+- (\d+)\s+- (\d+)\s+- (\d+)", note, re.S)
    meta["reqd_workgroup_size"] = list(want.groups()) if want else []
    p = plan(meta, source, inputs or {})
    Path(tmp, "chip.json").write_text(json.dumps(chip_config(chip)))
    Path(tmp, "kernarg").write_bytes(p["kernarg"])
    job = ["config chip.json", "object kernel.so", f"kernel {kernel}", "grid {} {} {}".format(*p["grid"]), "group {} {} {}".format(*p["group"]), f"dims {p['dims']}",
           f"segments {meta.get('private_segment_fixed_size', 0)} {p['group_bytes']}", f"kernarg {KERNARG}", f"load {KERNARG} kernarg", f"buffer {KERNARG} {max(len(p['kernarg']), 64)}", f"limit {limit}"]
    for i, a in enumerate(p["args"]):
        if a["kind"] == "buffer":
            a["before"] = (data or {}).get(a["name"]) or contents(a, i)
            if len(a["before"]) != a["bytes"]:
                raise Refused(f"{a['name']} was given {len(a['before']):,} bytes and has {a['bytes']:,}.")
            Path(tmp, f"in{i}").write_bytes(a["before"])
            job += [f"load {a['at']} in{i}", f"buffer {a['at']} {a['bytes']}", f"save {a['at']} {a['bytes']} out{i}"]
    if trace:
        job.append(f"trace trace {trace[0]} {trace[1]}")
    Path(tmp, "job").write_text("\n".join(job) + "\n")
    try:
        ran = subprocess.run([str(driver()), "job"], cwd=tmp, capture_output=True, text=True, timeout=60)
    except subprocess.TimeoutExpired:
        raise Refused("The kernel ran for over a minute in the emulator, so it was stopped. Give it a smaller grid.") from None
    try:
        got = json.loads(ran.stdout.strip().splitlines()[-1])
    except (ValueError, IndexError):
        raise Refused(f"The emulator stopped with no answer (code {ran.returncode}). {(ran.stderr.strip().splitlines() or [''])[-1][:300]}".strip()) from None
    if "why" in got:
        if "unknown word: trace" in got["why"]:
            raise Refused("The emulator was built before it could write down each step. Run python3 explorer.py amd-setup again; it only builds the part that changed.")
        raise Refused("The emulator refused: " + got["why"])
    for i, a in enumerate(p["args"]):
        if a["kind"] == "buffer":
            before, out = a.pop("before"), Path(tmp, f"out{i}")
            after = out.read_bytes() if out.exists() else before
            a["changed"] = after != before
            a["first"] = array.array(a["letter"], after[:8 * struct.calcsize(a["letter"])]).tolist()
            if keep:
                a["after"] = after
    out = shape(got, p, built, function, rows, chip, kernel)
    if trace:
        out["first"] = function["start"]
        out["trace"] = {"steps": Path(tmp, "trace.steps").read_bytes(), "moves": Path(tmp, "trace.moves").read_bytes(), "born": got["born"], "left_out": got["moves_left_out"]}
    return out


@functools.cache
def audited():
    """{chip: the instructions amd/emu/audit.py has compared with a real processor}"""
    try:
        got = json.loads((HERE / "emu/audit.json").read_text())
    except (OSError, ValueError):
        return {}
    return {chip: set(x["instructions"]) for chip, x in got["chips"].items() if not x["wrong"]} if got["rocjitsu"] == COMMIT else {}


def shape(got, p, built, function, rows, chip, kernel):
    """The driver's answer beside the listing: per instruction, per line, and for the whole run."""
    start = next(r["address"] for r in rows if "text" in r)                     # every function is in one section, so its others are at their distance from this
    here = {r["address"] - start & (1 << 64) - 1: i for i, r in enumerate(built["rows"]) if "address" in r and r.get("text")}
    at, elsewhere = {}, 0
    for pc, (runs, lanes, moves, moved, size, lines, fresh, how) in got["at"].items():
        i = here.get(int(pc))
        if i is None:
            elsewhere += runs
            continue
        at[i] = {"runs": runs, "lanes": lanes, "moves": moves, "moved": moved, "bytes": size, "lines": lines, "fresh": fresh, "space": how[:1], "how": how[1:]}
    rows = built["rows"]
    kinds, vector, wide, off, wides = {}, 0, 0, {}, set()
    for i, a in at.items():
        kind = rows[i]["kind"]
        kinds[kind] = kinds.get(kind, 0) + a["runs"]
        if kind in ("valu", "trans", "matrix", "vmem", "lds", "atomic", "scratch") and not rows[i]["op"].startswith(("v_readfirstlane", "v_readlane", "v_writelane")):
            vector, wide = vector + a["lanes"], wide + a["runs"] * got["wave_size"]
            wides.add(i)
            if rows[i]["line"]:
                off[where(rows[i])] = off.get(where(rows[i]), 0) + a["runs"] * got["wave_size"] - a["lanes"]
    known = audited().get(chip, set())
    unchecked = sorted({amdcore.base(rows[i]["op"]) for i in at if rows[i]["kind"] in ("valu", "trans", "matrix", "salu", "lds", "atomic", "vmem", "scratch")} - known)
    waves = [n for _, n in got["waves"]]
    strays = []
    for pc, address, size, lane, store in got["stray"]:
        i = here.get(pc)
        near = min((a for a in p["args"] if a["kind"] == "buffer"), key=lambda a: min(abs(address - a["at"]), abs(address - a["at"] - a["bytes"])), default=None)
        strays.append({"line": rows[i]["line"] if i is not None else None, "where": where(rows[i]) if i is not None else "", "row": i, "write": store, "size": size, "lane": lane, "near": near["name"] if near else None,
                       "offset": address - near["at"] if near else address})
    problem = None
    if got["stopped"]:
        problem = {"text": f"It was stopped after {got['instructions'] - 1:,} instructions, the most this runs. Give it a smaller grid.", "line": None}
    elif got.get("problem"):
        i = here.get(got["problem_at"])
        problem = {"text": got["problem"], "line": rows[i]["line"] if i is not None else None}
    items = p["grid"][0] * p["grid"][1] * p["grid"][2]
    return {"ok": got["ok"], "chip": chip, "kernel": kernel, "source": "simulated", "grid": p["grid"], "group": p["group"], "items": items, "groups": got["groups"], "wave_size": got["wave_size"],
            "waves": len(waves), "wave_least": min(waves, default=0), "wave_most": max(waves, default=0), "wave_mean": sum(waves) / len(waves) if waves else 0, "each_wave": got["waves"],
            "instructions": got["instructions"], "elsewhere": elsewhere, "barriers": got["barriers"], "kinds": kinds, "lanes_on": vector / wide if wide else None, "lanes_off_by_line": off, "vector": wides,
            "lines_touched": got["lines_touched"], "bytes_touched": got["lines_touched"] * LINE, "at": at, "args": p["args"], "strays": got["strays"], "stray": strays, "problem": problem,
            "notes": p["notes"], "unchecked": unchecked, "built": built}


def where(row):
    """An instruction's place in words: line 7, or line 7 of sum.rs when the file has code from several."""
    return f"line {row['line']}" + (f" of {Path(row['file']).name}" if row.get("file") else "") if row and row["line"] else ""


def by_line(got):
    """[{file, line, runs, share, lanes_on, bytes, lines, spaces}], the most instructions first. A line's lanes count its vector instructions only."""
    rows, out = got["built"]["rows"], {}
    for i, a in got["at"].items():
        r = rows[i]
        x = out.setdefault((r.get("file"), r["line"]), {"file": r.get("file"), "line": r["line"], "instructions": 0, "on": 0, "wide": 0, "bytes": 0, "local": 0, "lines": 0, "moved": 0, "row": i})
        x["instructions"] += a["runs"]
        if i in got["vector"]:
            x["on"], x["wide"] = x["on"] + a["lanes"], x["wide"] + a["runs"] * got["wave_size"]
        x["local" if a["space"] == "l" else "bytes"] += a["bytes"]
        x["lines"] += a["lines"]
    total = sum(x["instructions"] for x in out.values()) or 1
    return sorted(({**x, "share": x["instructions"] / total, "lanes_on": x["on"] / x["wide"] if x["wide"] else None} for x in out.values()), key=lambda x: -x["instructions"])


def signs(got):
    """What the counts say about how the kernel uses the card. Each is a fact about the run; how much time it costs, a count can't say."""
    out, lines, total = [], by_line(got), max(1, got["instructions"])
    if got["lanes_on"] is not None and got["lanes_on"] < 0.8:
        worst = max(got["lanes_off_by_line"], key=got["lanes_off_by_line"].get, default=None)
        out.append({"cause": "divergence", "line": int(worst.split()[1]) if worst else None, "text": f"{1 - got['lanes_on']:.0%} of the lanes were switched off in vector instructions" + (f", most of them on {worst}." if worst else "."),
                    "try": "Give the lanes of a wave the same amount of work: sort or group the items, or replace the branch with arithmetic."})
    if got["waves"] > 1 and got["wave_most"] > 1.25 * got["wave_mean"]:
        out.append({"cause": "imbalance", "line": None, "text": f"The longest wave ran {got['wave_most']:,} instructions and the average {got['wave_mean']:,.0f}, so some finish early.",
                    "try": "Give each work-group the same amount of work, or make the groups smaller and more."})
    if got["kinds"].get("sync", 0) > 0.02 * total:
        at = next((x["line"] for x in lines if any(got["built"]["rows"][i]["kind"] == "sync" and got["built"]["rows"][i]["line"] == x["line"] for i in got["at"])), None)
        out.append({"cause": "sync", "line": at, "text": f"One instruction in {total / got['kinds']['sync']:.0f} is a barrier.", "try": "Cross fewer barriers, or do more work between two of them."})
    rows = got["built"]["rows"]
    slow = {i: a["runs"] for i, a in got["at"].items() if re.match(r"v_(rcp|rsq|sqrt|div_)", rows[i]["op"])}
    if sum(slow.values()) > 0.03 * total:
        out.append({"cause": "divide", "line": rows[max(slow, key=slow.get)]["line"], "text": f"{sum(slow.values()) / total:.0%} of the instructions are parts of divisions or square roots.",
                    "try": "Multiply by a reciprocal worked out once, or use a native_ version if its error is acceptable."})
    far = [(i, a) for i, a in got["at"].items() if a["space"] == "g" and a["lines"] > 8 * a["moves"] and a["lines"] * LINE > 4 * a["bytes"]]
    if far:
        i, a = max(far, key=lambda x: x[1]["lines"])
        out.append({"cause": "memory", "line": rows[i]["line"], "text": f"The {rows[i]['op']}{' on ' + where(rows[i]) if rows[i]['line'] else ''} touches {a['lines'] / a['moves']:.0f} different {LINE}-byte lines each time and uses {a['bytes'] / a['lines'] / LINE:.0%} of what is in them.",
                    "try": "Make neighbouring lanes read neighbouring addresses."})
    return out


def answer(got):
    """The run without the parts only Python needs, for the page and for --json."""
    out = {k: v for k, v in got.items() if k not in ("built", "vector", "each_wave", "at", "trace", "first")}
    return {**out, "at": {str(i): a for i, a in got["at"].items()}, "by_line": by_line(got), "signs": signs(got)}
