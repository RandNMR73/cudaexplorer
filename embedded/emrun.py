"""Runs a kernel in QEMU, on the machine a board file names, and checks its results against the same code run on this Mac.

QEMU shows that code is right and which instructions ran. It doesn't model a pipeline, a cache or flash, so nothing here is a time, and
nothing may be turned into one. The whole of QEMU runs in the explorer's sandbox: no network, nothing read under /Users, and
writing only in the run's own folder, which is also all that the program inside can reach.
"""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import tempfile
import threading
import time
from pathlib import Path

import emcore as e

core, callplan, Refused = e.core, e.callplan, e.Refused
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


def _link(b, built_flags, tmp, p):
    """One program for the machine, in tmp/run.elf. It reads how long each buffer is when it starts, so it does for every size."""
    em, arch, lang = b["emulator"], b["build"]["arch"], p["lang"]
    ext = "cpp" if lang == "c++" else "c"
    Path(tmp, f"kernel.{ext}").write_text(p["source"], encoding="utf-8")
    Path(tmp, f"call.{ext}").write_text(callplan.adapter(p, lang))
    for f in (callplan.HERE / "em.h", callplan.HERE / "shared.h", RUNTIME / "harness.c", RUNTIME / "soft.c"):
        shutil.copy(f, tmp)
    shutil.copy(RUNTIME / START[arch], Path(tmp, "start.S"))
    ram, room = em["ram"], em["room"]
    Path(tmp, "run.ld").write_text((RUNTIME / "link.ld.in").read_text().format(rom=em["rom"], rom_size=em["rom_size"], ram="ram" if ram is not None else "rom", stack=_stack(em),
                                   ram_line=f"  ram (rwx) : ORIGIN = {ram:#x}, LENGTH = {room:#x}\n" if ram is not None else ""))
    host = [x for x in e.command(b, "c", "") if x != "-ffunction-sections"]
    # The source stands in two of these: by itself, exactly as it is listed, and around the call, which needs its types. The second one's copies of its functions give way.
    steps = [[*e.command(b, lang, built_flags), "-g1", "-c", f"kernel.{ext}", "-o", "kernel.o"],
             [*e.command(b, lang, " ".join(x for x in built_flags.split() if not x.startswith("-O"))), "-O1", "-w", "-g0", "-fno-builtin", *(["-fno-access-control"] if lang == "c++" else []), "-c", f"call.{ext}", "-o", "call.o"],
             [e.tool("llvm-objcopy"), "--weaken", "call.o"],
             [*host, "-O1", "-w", "-fno-builtin", "-c", "harness.c", "-o", "harness.o"],
             [*host, "-Os", "-w", "-ffreestanding", "-ffunction-sections", "-c", "soft.c", "-o", "soft.o"], [*host, "-c", "start.S", "-o", "start.o"],
             [*e.linker(), "-T", "run.ld", "--no-relax", "--gc-sections", "-z", "max-page-size=4096", "start.o", "harness.o", "kernel.o", "call.o", "soft.o", "-o", "run.elf"]]
    for args in steps:
        code, _, err = core._call(args, tmp, 30)
        if code == 0:
            continue
        lost = re.findall(r"undefined symbol: (\S+)", err)
        if lost:
            raise Refused(f"{p['function']} needs {', '.join(dict.fromkeys(lost))}, which the small library here doesn't have. It has memcpy, strlen and the like, sqrt, and the maths a core without the hardware needs.")
        if re.search(r"will not fit in region|section '\.(bss|data)'", err):
            raise Refused(f"The file's own variables don't fit the {room // 1024} KB this machine has for data.")
        raise Refused(e.reason(err))


def _stack(em):
    return min(STACK, em["room"] // 8)


def symbols(tmp):
    _, text, _ = core._call([e.tool("llvm-nm"), "run.elf"], tmp, 20)
    return {m[2]: int(m[1], 16) & ~1 for m in re.finditer(r"^([0-9a-f]+) \w (\S+)$", text, re.M)}


def _go(b, tmp, program, inputs, timeout, trace=None):
    """Start QEMU on run.elf. Returns what the function left and the stack's depth. With `trace`, an address range to follow, counts what ran at each address."""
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
    if proc.returncode == 4:
        raise Refused("The data doesn't fit this machine's memory. Choose a smaller n.")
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
            hits = ran(f)
    out = b"" if cut else Path(tmp, "out.bin").read_bytes()
    return out, hits, cut


def ran(log):
    """How often each address ran, from QEMU's log. QEMU logs an instruction before it runs. Interrupted right there, it says that it stopped before it, and logs the same one again later."""
    hits = {}
    for t in log:
        m = re.match(r"(?:Trace \d+: \S+ \[[0-9a-f]+/|(Stopped) execution of TB chain before \S+ \[)([0-9a-f]+)[/\]]", t)
        if m:
            pc = int(m[2], 16)
            hits[pc] = hits.get(pc, 0) + (-1 if m[1] else 1)
    return hits


def place(b, tmp, pc):
    """` at line 12`, when the address leads to one."""
    code, text, _ = core._call([*e.disassembler(b), "-l", "--no-show-raw-insn", f"--start-address={pc & ~1:#x}", f"--stop-address={(pc & ~1) + 4:#x}", "run.elf"], tmp, 20)
    m = re.search(r"^; .*?\bkernel\.\w+:(\d+)", text, re.M) if code == 0 else None
    return f" at line {m[1]}" if m else ""


def _fits(b, p, n):
    """The largest size up to the wanted one whose data fits the machine's memory."""
    room = b["emulator"]["room"] - 2 * _stack(b["emulator"])
    while True:
        now = callplan.sized(p, n)
        if now["bytes"] + 48 * len(p["sites"]) <= room or n <= 1:
            return now
        n //= 2


def _dumped(raw):
    """What the function left, and how deep the stack went, which the harness puts last."""
    return raw[:-4], int.from_bytes(raw[-4:], "little")


def run(source, board_id, flags=None, lang="c", n=None, function=None):
    """Run a function in QEMU once for its results, then once more at a small size to count every instruction."""
    b = e.board(board_id)
    flags = b["build"]["opt"] if flags is None else flags
    program, p, em = emulator(b), e.plan(source, b, flags, lang, function), b["emulator"]
    want = int(n or p["n"])
    now = _fits(b, p, want)
    size, limit = now["n"], p["tolerance"] if p["tolerance"] is not None else 1e-5

    def judged(got, other):
        x = callplan.compare(p, got, other)
        return dict(x, tolerance=limit, ok=x["same"] or x["max"] is not None and x["max"] <= limit)
    with ONE, tempfile.TemporaryDirectory(prefix="emb-") as tmp:
        _link(b, flags, tmp, p)
        words = callplan.packed(p, now)
        got, deep = _dumped(_go(b, tmp, program, words + b"t", 20)[0])
        try:
            same = judged(got, callplan.mac(p, words, "target", 15))
        except Refused as err:                              # code for this chip only, such as one that writes to its registers
            same = {"same": False, "max": None, "ok": None, "why": str(err)}
        out = {"kind": "simulated", "board": board_id, "machine": em["machine"], "exact": em["exact"], "says": em["says"], "source": em["source"], "function": p["function"], "inputs": now["says"], "n": size, "wanted": want, "mac": same, "stack": deep,
               "notes": [f"n = {want:,} needs more memory than this machine has for data ({em['room'] // 1024} KB), so it ran at n = {size:,}."] if size != want else [], "reference": None}
        if p["reference"]:
            out["reference"] = judged(got, _dumped(_go(b, tmp, program, words + b"r", 20)[0])[0])
        out["ran"] = _traced(b, tmp, p, size, program)
    return out


def _traced(b, tmp, p, size, program):
    """One run at a small size with every instruction counted."""
    small = min(size, 64)
    now = callplan.sized(p, small)
    while small > 1 and now["bytes"] > 4096:
        small //= 2
        now = callplan.sized(p, small)
    at = symbols(tmp)
    _, hits, cut = _go(b, tmp, program, callplan.packed(p, now) + b"t", 30, (at["__kernel"], at["__soft_end"]))
    return count(b, tmp, p, at, hits, small, cut)


def share(source, board_id, flags=None, lang="c", rows=False, function=None):
    """Only the counts, for how much of the work is in software routines. A second in QEMU, and nothing is compared with this Mac."""
    b = e.board(board_id)
    flags = b["build"]["opt"] if flags is None else flags
    program, p = emulator(b), e.plan(source, b, flags, lang, function)
    with ONE, tempfile.TemporaryDirectory(prefix="emb-") as tmp:
        _link(b, flags, tmp, p)
        got = _traced(b, tmp, p, _fits(b, p, p["n"])["n"], program)
    return {k: got[k] for k in ("kind", "n", "cut", "kernel", "library", "note", *(("rows",) if rows else ()))}


def count(b, tmp, p, at, hits, n, cut):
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
            rows.setdefault(p["function"] if inside == p["symbol"] else e.nice(inside), {})[pc - starts[inside]] = times
        else:
            soft += times
            helpers[inside] = helpers.get(inside, 0) + times
    return {"kind": "simulated", "n": n, "cut": cut, "kernel": mine, "library": soft, "per_n": (mine + soft) / n, "rows": rows,
            "lines": sorted(({"line": k, "times": v} for k, v in lines.items() if k), key=lambda x: -x["times"]),
            "library_parts": sorted(({"name": k, "times": v} for k, v in helpers.items()), key=lambda x: -x["times"])[:12],
            "note": "Counted for the small library this explorer brings. The library on a real board takes a different number of instructions." if soft else ""}
