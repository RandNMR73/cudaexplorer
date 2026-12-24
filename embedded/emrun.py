"""Runs a kernel in QEMU, on the machine a board file names, and checks its results against the same code run on this Mac.

QEMU shows that code is right and which instructions ran. It doesn't model a pipeline, a cache or flash, so nothing here is a time, and
nothing may be turned into one. The whole of QEMU runs in the explorer's sandbox: no network, nothing read under /Users, and
writing only in the run's own folder, which is also all that the program inside can reach.
"""
from __future__ import annotations

import array
import os
import re
import shutil
import subprocess
import tempfile
import threading
import time
from pathlib import Path

import emcore as e

core, Refused = e.core, e.Refused
RUNTIME = e.HERE / "runtime"
START = {"arm64": "start_a64.S", "thumb": "start_m.S", "riscv32": "start_rv.S"}
STACK = 4096
TRACED = 400_000                    # the most instructions that are followed one by one
ONE = threading.Lock()              # one emulator at a time
_WHY = {"arm64": lambda why: {0x25: "it read or wrote a bad address", 0x24: "it read or wrote a bad address", 0x21: "it jumped to a bad address", 0x35: "it used an address that isn't aligned", 0x00: "this core doesn't have that instruction"}.get(why >> 26 if why >> 26 != 0x25 or why & 0x3f != 0x21 else 0x35, f"the processor reported {why:#x}"),
        "riscv32": lambda why: {0: "it jumped to an address that isn't aligned", 2: "this core doesn't have that instruction", 4: "it read an address that isn't aligned", 6: "it wrote to an address that isn't aligned", 5: "it read a bad address", 7: "it wrote to a bad address", 1: "it jumped to a bad address"}.get(why, f"the processor reported {why:#x}"),
        "thumb": lambda why: "it used an address that isn't aligned" if why >> 24 & 1 else "it divided by zero" if why >> 25 & 1 else "this core doesn't have that instruction" if why >> 16 & 9 else "it read or wrote a bad address, or on a Cortex-M0+ one that isn't aligned" if not why or why & 0xff00 else f"the processor reported {why:#x}"}


def emulator(b):
    """The program that emulates this board, or a reason there is none."""
    em = b["emulator"]
    if not em:
        raise Refused("QEMU has no machine like this board.")
    path = shutil.which(em["program"], path="/opt/homebrew/bin:/usr/local/bin:/usr/bin")
    if not path:
        raise Refused(f"This needs {em['program']}, which isn't installed: brew install qemu.")
    if not e.linker():
        raise Refused("Running needs a linker for these chips, and there is none here. brew install lld, or install Rust, which has one. The listing, the timing and the compiler steps work without it.")
    return path


def ready(b):
    try:
        emulator(b)
        return ""
    except Refused as err:
        return str(err)


def fill(kind, count, seed):
    """The same numbers cpu/harness.h puts in a buffer, so both runs start from the same bits."""
    s, out = (seed * 2654435761 + 1) & 0xffffffff, array.array(core.TYPES[kind][0])
    for _ in range(count):
        s ^= s << 13 & 0xffffffff
        s ^= s >> 17
        s ^= s << 5 & 0xffffffff
        out.append(0.5 + (s >> 9) / 8388608.0 if kind in ("float", "double") else s & 63)
    return out.tobytes()


def _main(p, n, lengths, function, wide):
    """The few lines around harness.h. A size_t is 32 bits on a microcontroller, so it is declared as the kernel has it."""
    decl, args, more, moves, k = [], [], [], [], 0
    for x in p["params"]:
        kind = "size_t" if x["name"] in wide else x["type"]
        if x["role"] == "n":
            decl.append(x["type"])
            args.append(f"({x['type']}){n}")
        elif x["role"] == "scalar":
            v = float(core.evaluate(x["value"], n))
            decl.append(kind)
            args.append(f"({kind}){v.hex() if x['type'] in ('float', 'double') else int(v)}")
        else:
            decl.append(("" if x["out"] else "const ") + x["type"] + " *")
            more.append(f"static {x['type']} b{k}[{lengths[k]}] __attribute__((aligned(16)));")
            args.append(f"b{k}")
            moves.append(f"b{k}")
            k += 1
    each = lambda op: "".join(f" move({op}, f, {x}, sizeof {x});" for x in moves)  # noqa: E731
    return ("#include \"harness.h\"\n#ifdef __cplusplus\nextern \"C++\"\n#endif\n" f"void {function}({', '.join(decl)});\n" + "\n".join(more)
            + f"\nstatic void call(void) {{ {function}({', '.join(args)}); }}\n#ifdef __cplusplus\nextern \"C\"\n#endif\nvoid go(void) {{ word f = open_(\"in.bin\", 6, 1);{each(6)} semi(2, &f);\n"
            f"  word deep = around(call); f = open_(\"out.bin\", 7, 5);{each(5)} move(5, f, &deep, sizeof deep); semi(2, &f); leave(0); }}\n")


def _link(b, built_flags, tmp, source, p, n, function, lang):
    """One program for the machine, in tmp/run.elf."""
    em, arch = b["emulator"], b["build"]["arch"]
    ext = "cpp" if lang == "c++" else "c"
    lengths = core.counts(p, n)[0]
    head = re.search(r"\bvoid\s+kernel\s*\(([^)]*)\)", core.blank_comments(source)).group(1)
    wide = set(re.findall(r"\bsize_t\s+(\w+)", head))
    Path(tmp, f"kernel.{ext}").write_text(source, encoding="utf-8")
    Path(tmp, f"main.{ext}").write_text(_main(p, n, lengths, function, wide))
    shutil.copy(RUNTIME / "harness.h", tmp)
    shutil.copy(RUNTIME / "soft.c", tmp)
    shutil.copy(RUNTIME / START[arch], Path(tmp, "start.S"))
    ram = em["ram"]
    room = em["room"]
    stack = min(STACK, room // 8)
    Path(tmp, "run.ld").write_text((RUNTIME / "link.ld.in").read_text().format(rom=em["rom"], rom_size=em["rom_size"], ram="ram" if ram is not None else "rom", stack=stack,
                                   ram_line=f"  ram (rwx) : ORIGIN = {ram:#x}, LENGTH = {room:#x}\n" if ram is not None else ""))
    cmd = e.command(b, "c", "")
    host = [x for x in cmd if x != "-ffunction-sections"]
    steps = [[*e.command(b, lang, built_flags), "-g1", "-c", f"kernel.{ext}", "-o", "kernel.o"],
             [*(e.command(b, lang, "") if lang == "c++" else host), "-O1", "-w", "-fno-builtin", "-c", f"main.{ext}", "-o", "main.o"],
             [*host, "-Os", "-w", "-ffreestanding", "-c", "soft.c", "-o", "soft.o"], [*host, "-c", "start.S", "-o", "start.o"],
             [*e.linker(), "-T", "run.ld", "--no-relax", "-z", "max-page-size=4096", "start.o", "main.o", "kernel.o", "soft.o", "-o", "run.elf"]]
    for args in steps:
        code, _, err = core._call(args, tmp, 30)
        if code == 0:
            continue
        lost = re.findall(r"undefined symbol: (\S+)", err)
        if lost:
            raise Refused(f"The kernel needs {', '.join(dict.fromkeys(lost))}, which the small library here doesn't have. It has memcpy and the like, sqrt, and the maths a core without the hardware needs.")
        if re.search(r"will not fit in region|section '\.(bss|data)'", err):
            raise Refused(f"It doesn't fit the {room // 1024} KB this machine has for data. Choose a smaller n.")
        found = [x["text"] for x in core._problems(err) if x["level"] == "error"]
        raise Refused(found[0] if found else (err.strip().splitlines() or ["The build failed."])[0][:300])
    return lengths


def symbols(tmp):
    _, text, _ = core._call([e.tool("llvm-nm"), "run.elf"], tmp, 20)
    return {m[2]: int(m[1], 16) & ~1 for m in re.finditer(r"^([0-9a-f]+) \w (\S+)$", text, re.M)}


def _go(b, tmp, program, inputs, timeout, trace=None):
    """Start QEMU on run.elf. Returns the buffers and the stack's depth. With `trace`, an address range to follow, counts what ran at each address."""
    em, real = b["emulator"], os.path.realpath(tmp)
    Path(tmp, "in.bin").write_bytes(inputs)
    for f in ("out.bin", "fault.bin", "trace.log"):
        Path(tmp, f).unlink(missing_ok=True)
    cmd = [program, "-machine", em["machine"], *(["-cpu", em["cpu"]] if em["cpu"] else []), "-display", "none", "-monitor", "none", "-serial", "none", "-no-reboot",
           *(["-bios", "none"] if b["build"]["arch"] == "riscv32" else []), "-semihosting-config", "enable=on,target=native", "-kernel", "run.elf"]
    if trace:
        cmd += ["-accel", "tcg,one-insn-per-tb=on", "-d", "exec,nochain", "-dfilter", f"{trace[0]:#x}..{trace[1] - 1:#x}", "-D", "trace.log"]
    box = ["/usr/bin/sandbox-exec", "-p", core.SANDBOX.format(tmp=real)]
    env = {"PATH": "/usr/bin:/bin", "HOME": real, "TMPDIR": real, "LC_ALL": "C"}
    log = Path(tmp, "trace.log")
    with open(Path(tmp, "said.txt"), "wb") as said:
        proc = subprocess.Popen([*box, *cmd], cwd=real, env=env, stdin=subprocess.DEVNULL, stdout=said, stderr=said, start_new_session=True)
        end, cut = time.monotonic() + timeout, False
        try:
            while proc.poll() is None:
                if time.monotonic() > end:
                    raise Refused(f"It was still running in QEMU after {timeout} seconds, so it was stopped. Choose a smaller n.")
                if trace and log.exists() and log.stat().st_size > TRACED * 110:
                    cut = True
                    break
                time.sleep(0.01)
        finally:
            if proc.poll() is None:
                proc.kill()
            proc.wait()
    if Path(tmp, "fault.bin").exists() and proc.returncode == 3:
        size = 8 if b["build"]["arch"] == "arm64" else 4
        raw = Path(tmp, "fault.bin").read_bytes()
        pc, why = (int.from_bytes(raw[i * size:(i + 1) * size], "little") for i in range(2))
        raise Refused(f"It stopped in QEMU{place(b, tmp, pc)}: {_WHY[b['build']['arch']](why)}.")
    if not cut and (proc.returncode != 0 or not Path(tmp, "out.bin").exists()):
        text = Path(tmp, "said.txt").read_text(errors="replace").strip().splitlines()
        raise Refused(f"QEMU ended with code {proc.returncode}: " + (text[0][:300] if text else "it gave no reason") + ".")
    hits = {}
    if trace:
        with open(log, encoding="ascii", errors="replace") as f:
            for t in f:
                m = re.match(r"Trace \d+: \S+ \[[0-9a-f]+/([0-9a-f]+)/", t)
                if m:
                    pc = int(m[1], 16)
                    hits[pc] = hits.get(pc, 0) + 1
    out = b"" if cut else Path(tmp, "out.bin").read_bytes()
    return out, hits, cut


def place(b, tmp, pc):
    """` at line 12 of the kernel`, when the address leads to one."""
    code, text, _ = core._call([*e.disassembler(b), "-l", "--no-show-raw-insn", f"--start-address={pc & ~1:#x}", f"--stop-address={(pc & ~1) + 4:#x}", "run.elf"], tmp, 20)
    m = re.search(r"^; .*?\bkernel\.\w+:(\d+)", text, re.M) if code == 0 else None
    return f" at line {m[1]}" if m else ""


def _outputs(p, lengths, raw):
    """Only the buffers the kernel writes, as cpu/harness.h dumps them, and the stack's depth after them."""
    keep, off = b"", 0
    for x, count in zip([x for x in p["params"] if x["role"] == "buffer"], lengths):
        size = count * core.TYPES[x["type"]][1]
        keep += raw[off:off + size] if x["out"] else b""
        off += size
    return keep, int.from_bytes(raw[off:off + 4], "little")


def on_this_mac(source, p, n, flags, lang, function="kernel"):
    """The same code, built for this Mac and run in the same sandbox: the results to compare with."""
    compiler = "clang" if "clang" in core.tools()["compilers"] else "apple-clang"
    source = re.sub(r'section\s*\(\s*"[^"]*"\s*\)', "used", source)     # a chip's RAM section has a name that a Mac program can't have
    with tempfile.TemporaryDirectory(prefix="emb-") as tmp:
        host = " ".join(f for f in flags.split() if not f.startswith("-m"))
        core._build(tmp, source, p, compiler, "arm-native", host + " -ffp-contract=off", lang, function)
        core._execute(tmp, function, ["dump", n, 1, 1, "mac.bin", *core._given(p, n)], 15)
        return Path(tmp, "mac.bin").read_bytes()


def fits(p, n, room):
    """The largest n up to the wanted one whose buffers fit the machine's memory for data."""
    while n > 1:
        try:
            if core.counts(p, n)[1] <= room:
                break
        except Refused:
            pass
        n = max(1, n // 2)
    return n


def run(source, board_id, flags=None, lang="c", n=None):
    """Run a kernel in QEMU once for its results, then once more at a small size to count every instruction."""
    b, p = e.board(board_id), core.plan(source)
    program, flags = emulator(b), b["build"]["opt"] if flags is None else flags
    want = int(n or p["n"])
    em = b["emulator"]
    size = fits(p, want, em["room"] - 2 * min(STACK, em["room"] // 8))
    with ONE, tempfile.TemporaryDirectory(prefix="emb-") as tmp:
        lengths = _link(b, flags, tmp, source, p, size, "kernel", lang)
        kinds = [x["type"] for x in p["params"] if x["role"] == "buffer"]
        inputs = lambda ls: b"".join(fill(k, c, i + 1) for i, (k, c) in enumerate(zip(kinds, ls)))  # noqa: E731
        raw, _, _ = _go(b, tmp, program, inputs(lengths), 20)
        got, deep = _outputs(p, lengths, raw)
        mac = on_this_mac(source, p, size, flags, lang)
        same = core._compare(got, mac, p, size)
        limit = p["tolerance"] if p["tolerance"] is not None else 1e-5
        same.update(tolerance=limit, ok=same["same"] or same["max"] is not None and same["max"] <= limit)
        out = {"kind": "simulated", "board": board_id, "machine": em["machine"], "exact": em["exact"], "says": em["says"], "source": em["source"], "n": size, "wanted": want, "mac": same, "stack": deep,
               "notes": [f"n = {want:,} needs more memory than this machine has for data ({em['room'] // 1024} KB), so it ran at n = {size:,}."] if size != want else [], "reference": None}
        if p["reference"]:
            _link(b, flags, tmp, source, p, size, "reference", lang)
            ref, _ = _outputs(p, lengths, _go(b, tmp, program, inputs(lengths), 20)[0])
            check = core._compare(got, ref, p, size)
            check.update(tolerance=limit, ok=check["same"] or check["max"] is not None and check["max"] <= limit)
            out["reference"] = check
        out["ran"] = _traced(b, flags, tmp, source, p, size, lang, program)
    return out


def _traced(b, flags, tmp, source, p, size, lang, program):
    """One run at a small size with every instruction counted."""
    small = min(size, 64)
    while small > 1 and sum(core.counts(p, small)[0]) > 512:
        small //= 2
    lengths = _link(b, flags, tmp, source, p, small, "kernel", lang)
    kinds = [x["type"] for x in p["params"] if x["role"] == "buffer"]
    at = symbols(tmp)
    _, hits, cut = _go(b, tmp, program, b"".join(fill(k, c, i + 1) for i, (k, c) in enumerate(zip(kinds, lengths))), 30, (at["__kernel"], at["__soft_end"]))
    return count(b, tmp, at, hits, small, cut)


def share(source, board_id, flags=None, lang="c", rows=False):
    """Only the counts, for how much of the work is in software routines. A second in QEMU, and nothing is compared with this Mac."""
    b, p = e.board(board_id), core.plan(source)
    program = emulator(b)
    with ONE, tempfile.TemporaryDirectory(prefix="emb-") as tmp:
        got = _traced(b, b["build"]["opt"] if flags is None else flags, tmp, source, p, fits(p, p["n"], b["emulator"]["room"] - 2 * STACK), lang, program)
    return {k: got[k] for k in ("kind", "n", "cut", "kernel", "library", "note", *(("rows",) if rows else ()))}


def count(b, tmp, at, hits, n, cut):
    """How often each instruction ran: the kernel's own by line and address, and what the software routines took, apart."""
    _, text, _ = core._call([*e.disassembler(b), "-l", "--no-show-raw-insn", f"--start-address={at['__kernel']:#x}", f"--stop-address={at['__soft_end']:#x}", "run.elf"], tmp, 20)
    line, inside, lines, helpers, rows, mine, soft = None, None, {}, {}, {}, 0, 0
    starts = {}
    for t in text.splitlines():
        m = re.match(r"([0-9a-f]+) <(.+)>:$", t)
        if m:
            if not m[2].startswith("$"):
                inside, line = m[2], None
                starts[inside] = int(m[1], 16)
            continue
        m = re.match(r"; (.*):(\d+)(?: \(discriminator \d+\))?$", t)
        if m:
            line = int(m[2]) or None if re.search(r"(^|/)kernel\.\w+$", m[1]) else None
            continue
        m = re.match(r"\s*([0-9a-f]+):\s+(\S+)", t)
        times = hits.get(int(m[1], 16), 0) if m else 0
        if not times:
            continue
        pc = int(m[1], 16)
        if pc < at["__kernel_end"]:
            mine += times
            lines[line] = lines.get(line, 0) + times
            rows.setdefault(e.nice(inside), {})[pc - starts[inside]] = times
        else:
            soft += times
            helpers[inside] = helpers.get(inside, 0) + times
    return {"kind": "simulated", "n": n, "cut": cut, "kernel": mine, "library": soft, "per_n": (mine + soft) / n, "rows": rows,
            "lines": sorted(({"line": k, "times": v} for k, v in lines.items() if k), key=lambda x: -x["times"]),
            "library_parts": sorted(({"name": k, "times": v} for k, v in helpers.items()), key=lambda x: -x["times"])[:12],
            "note": "Counted for the small library this explorer brings. The library on a real board takes a different number of instructions." if soft else ""}
