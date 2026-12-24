"""Vortex, an open-source RISC-V GPU, with one core of 4 warps of 4 threads. docs/PERF_RTL.md says what each name means."""
import os
import subprocess
import sys
from pathlib import Path

from . import program

LANGUAGE, ASSEMBLY = "cpp", "riscv"
TITLE = "Vortex GPU"
ABOUT = "An open-source RISC-V GPU: one core of 4 warps of 4 threads, with instruction and data caches, and a memory of fixed latency around it."
SOURCE = {"files": ["top.sv"], "licence": "Apache-2.0 (Vortex); this repository's (top.sv, kernel.h)",
          "fetch": {"url": "https://github.com/vortexgpgpu/vortex", "commit": "293c4c908e99a061485270ecfe26c24e716f463a",
                    "paths": ["/hw/rtl/", "/hw/dpi/", "/sw/kernel/include/", "/ci/gen_config.py", "/VX_config.toml", "/VX_types.toml", "/LICENSE"]}}
TOP, CLOCK, RESET, DONE = "vortex_run", "clk", "reset", "done"
READABLE = ["vortex_run"]
DEFINES = ["SIMULATION", "VX_CFG_XLEN=32", "VX_CFG_XLEN_32", "VX_CFG_FPU_TYPE=STD", "VX_CFG_FPU_TYPE_STD"]
VERILATOR = [*(f"-D{x}" for x in DEFINES), "--language", "1800-2012", "--replication-limit", "65536", "-Wno-REDEFMACRO", "-I{src}/gen", "-I{src}/hw", "-I{src}/hw/dpi",
             "-I{src}/hw/rtl", *(f"-I{{src}}/hw/rtl/{x}" for x in ("libs", "interfaces", "core", "mem", "vm", "cache", "fpu")),
             "{src}/hw/rtl/VX_gpu_pkg.sv", "{src}/hw/rtl/fpu/VX_fpu_pkg.sv", "{src}/hw/rtl/VX_trace_pkg.sv"]
TARGETS = {"vortex": {"name": "Vortex, 1 core x 4 warps x 4 threads, memory 60 cycles away", "flags": []}}
CLOCK_HZ = 3e8                                      # about what Vortex reaches in large FPGAs; only to draw a run in seconds
INDEX = {"w": 4}
ROOT = Path()                                       # where the fetched source is; set before load() is called
RESET_CYCLES, DRAIN_CYCLES, MAX_CYCLES = 20, 4000, 2_000_000     # after the end the data cache is written back to memory

W = "vortex_run.g_warp[{w}]."
SIGNALS = {n: "vortex_run." + n for n in "f_fire f_tag f_pc f_warp d_fire d_tag d_kind d_stop i_fire i_ready o_valid o_tag x_fire x_tag x_unit c_fire c_tag full out reads "
                                         "writes answers running kernel_left m_fetch busy state".split()}
SIGNALS |= {n + "[w]": W + n for n in "alive stalled kept_out valid start ready next tag pc lanes kind waits_reg waits_flag waits_unit by_kind by unit by_missed stop stop_op "
                                      "stop_tag stopped refill fetching fetch_missed".split()}
SIGNALS |= {f"miss{b}": f"vortex_run.g_miss[{b}].fire" for b in range(2)} | {f"miss{b}_tag": f"vortex_run.g_miss[{b}].tag" for b in range(2)}
SIGNALS |= {f"last{u}": f"vortex_run.last[{u}]" for u in range(4)}

# the kinds in top.sv
INT, MUL, DIV, LOAD, FLOAT, FDIV, SFU, BRANCH, STORE = range(1, 10)
REG = ["valid[w]", "ready[w]", "waits_reg[w]", "by_kind[w]", "by[w]"]
UNIT = ["valid[w]", "ready[w]", "waits_unit[w]", "unit[w]", "full"]
HALTED = ["valid[w]", "stalled[w]", "stopped[w]", "stop[w]", "stop_tag[w]"]
FETCH = ["valid[w]", "f_fire", "f_warp", "fetching[w]", "d_fire"]


def on(kind, cause, detail, more=(), and_=""):
    return {"when": f"valid[w] and !ready[w] and waits_reg[w] and by_kind[w] == {kind}{and_}", "cause": cause, "detail": detail, "by": "by[w]", "signals": [*REG, *more]}


def full(unit, cause, detail, more=(), and_=""):
    return {"when": f"valid[w] and !ready[w] and waits_unit[w] and unit[w] == {unit}{and_}", "cause": cause, "detail": detail, "signals": [*UNIT, *more]}


def stop(test, cause, detail, more=()):
    return {"when": f"!valid[w] and stopped[w] and {test}", "cause": cause, "detail": detail, "by": "stop_tag[w]", "signals": [*HALTED, *more]}


ISSUE = {
    "unit": "warp {w}", "kind": "warp", "parent": "core", "slot": "core", "slot_kind": "core",
    "alive": "alive[w]", "fires": "start[w]", "valid": "valid[w]", "pc": "pc[w]", "tag": "tag[w]", "tags": "global",
    "lanes": 4, "active": "ones(lanes[w])", "lanes_word": "threads switched off",
    "work": [{"when": f"kind[w] == {FLOAT} or kind[w] == {FDIV}", "cause": "compute", "detail": "floating-point instructions"},
             {"when": f"kind[w] == {LOAD} or kind[w] == {STORE}", "cause": "compute", "detail": "loads and stores"},
             {"when": f"kind[w] == {INT} or kind[w] == {MUL} or kind[w] == {DIV}", "cause": "compute", "detail": "integer instructions, addresses included"},
             {"when": f"kind[w] == {BRANCH}", "cause": "overhead", "detail": "branches and jumps"},
             {"when": f"kind[w] == {SFU}", "cause": "overhead", "detail": "warp control and special registers"}],
    "waits": [
        on(LOAD, "memory", "register comes from a load that missed the data cache", ["by_missed[w]", "out", "reads", "answers"], " and by_missed[w]"),
        on(LOAD, "dependency", "register comes from a load, on its way from the data cache", ["by_missed[w]"], " and !by_missed[w]"),
        on(FLOAT, "dependency", "register still in the floating-point pipeline"),
        on(DIV, "divide", "register comes from the integer divider"),
        on(FDIV, "divide", "register comes from a floating-point division or square root"),
        on(MUL, "dependency", "register still in the multiplier"),
        on(INT, "dependency", "register still in the integer pipeline"),
        on(SFU, "dependency", "register comes from a special register or a split"),
        {"when": "valid[w] and !ready[w] and waits_flag[w]", "cause": "dependency", "detail": "floating-point flags still being set", "signals": ["valid[w]", "ready[w]", "waits_flag[w]"]},
        full(1, "memory", "load/store unit full behind data cache misses", ["out", "reads", "answers"], " and out != 0"),
        full(1, "sharing", "load/store unit's queue is full", ["out"], " and out == 0"),
        full(3, "divide", "floating-point unit full behind a division", ["last3"], f" and last3 == {FDIV}"),
        full(3, "sharing", "floating-point unit's queue is full", ["last3"], f" and last3 != {FDIV}"),
        full(0, "divide", "integer unit full behind a division", ["last0"], f" and last0 == {DIV}"),
        full(0, "sharing", "integer unit's queue is full", ["last0"], f" and last0 != {DIV}"),
        full(2, "sharing", "special function unit's queue is full", ["last2"]),
        {"when": "valid[w] and ready[w] and i_fire", "cause": "sharing", "detail": "another warp's turn at the one issue port", "signals": ["valid[w]", "ready[w]", "start[w]", "i_fire"]},
        {"when": "valid[w] and ready[w] and !i_ready", "cause": "sharing", "detail": "register reads backed up", "signals": ["valid[w]", "ready[w]", "i_ready", "o_valid", "x_fire"]},
        {"when": f"!valid[w] and !stopped[w] and (refill[w] == {BRANCH} or stop[w] == {BRANCH}) and !fetch_missed[w]", "cause": "branch", "detail": "fetching again after a branch or jump",
         "by": "stop_tag[w]", "signals": [*FETCH, "refill[w]", "stop[w]", "stopped[w]"]},
        {"when": "!valid[w] and next[w]", "cause": "frontend", "detail": "decoded, on its way to the issue stage", "signals": ["valid[w]", "next[w]", "d_fire"]},
        stop(f"stop[w] == {BRANCH}", "branch", "fetch stopped until the branch or jump is decided"),
        stop(f"stop[w] == {SFU} and stop_op[w] == 4", "imbalance", "at a barrier, other warps are not", ["stop_op[w]", "running"]),
        stop(f"stop[w] == {SFU} and stop_op[w] == 10", "sync", "the warp's own work ending before its block does", ["stop_op[w]", "out"]),
        stop(f"stop[w] == {SFU} and (stop_op[w] == 2 or stop_op[w] == 3)", "divergence", "fetch stopped for a split or join of the threads", ["stop_op[w]", "lanes[w]"]),
        stop("stop[w] != 0", "overhead", "fetch stopped for warp control or a special register", ["stop_op[w]"]),
        {"when": "!valid[w] and fetch_missed[w]", "cause": "frontend", "detail": "instruction cache miss", "signals": [*FETCH, "fetch_missed[w]", "m_fetch"]},
        {"when": "!valid[w]", "cause": "frontend", "detail": "fetching: a warp has one instruction on its way at a time", "signals": [*FETCH, "stalled[w]"]}],
    "idle": [{"when": "running != 0 and !kernel_left", "cause": "imbalance", "detail": "no block left for this warp, others still run", "signals": ["alive[w]", "running", "kernel_left"]},
             {"when": "running != 0 or kernel_left", "cause": "launch", "detail": "being given its next block", "signals": ["alive[w]", "running", "kernel_left"]},
             {"when": "running == 0", "cause": "launch", "detail": "starting and stopping", "signals": ["alive[w]", "running", "state", "busy"]}]}

STAGES = [
    {"name": "Fetch", "at": "f_fire", "tag": "f_tag", "pc": "f_pc"},
    {"name": "Decode", "at": "d_fire", "tag": "d_tag"},
    {"name": "Wait", "at": "valid[w]", "tag": "tag[w]", "pc": "pc[w]"},
    {"name": "Start", "at": "start[w]", "tag": "tag[w]"},
    {"name": "Registers", "at": "o_valid", "tag": "o_tag"},
    {"name": "Execute", "at": "x_fire", "tag": "x_tag"},
    *({"name": "Memory", "at": f"miss{b}", "tag": f"miss{b}_tag"} for b in range(2)),
    {"name": "Done", "at": "c_fire", "tag": "c_tag", "end": True}]

PARTS = [{"unit": "memory", "kind": "memory", "parent": "chip", "busy": "out != 0"},
         *({"unit": n, "kind": k, "parent": "core", "busy": f"x_fire and x_unit == {u}"} for u, (n, k) in enumerate(
             (("ALU", "integer unit"), ("LSU", "load/store unit"), ("SFU", "special function unit"), ("FPU", "floating-point unit"))))]
MOVES = [{"from": "memory", "to": "core", "bytes": "64 * ones(answers)", "most": 128},
         {"from": "core", "to": "memory", "bytes": "64 * ones(writes)", "most": 128}]
LIMITS = [{"reason": "the core starts one instruction a cycle", "all": "i_fire"},
          {"reason": "the memory moves two 64-byte lines a cycle", "all": "ones(reads) + ones(writes)", "per": 2}]
ADVICE = {
    "memory": {"try": "Touch fewer cache lines: walk arrays in order so that the 16 numbers of a line are used together, and work on pieces that fit the data cache."},
    "dependency": {"try": "Put independent instructions between a result and its use: work on several numbers at once, or unroll the loop."},
    "divide": {"try": "Multiply by the reciprocal, worked out once, instead of dividing."},
    "branch": {"try": "Unroll the loop: Vortex stops fetching a warp at every branch until it is decided.", "also": ["overhead"]},
    "divergence": {"try": "Give the threads of a warp the same work, or choose between two values without an if."},
    "imbalance": {"try": "Give every block the same amount of work, or use more, smaller blocks."},
    "frontend": {"try": "Use more warps: each has one instruction on its way at a time, so with few warps the front end can't keep the core busy."},
    "overhead": {"try": "Unroll loops so that fewer instructions only count and jump."},
    "sharing": {"try": "Mix instructions for different units: only a few may be on their way to one unit at a time, so a run of one kind has to queue."},
    "launch": {"try": "Give each block more work, so that fewer blocks are started."}}
NOTES = ["The memory is this tool's own: every read takes 60 cycles, and it never refuses one. A board's DRAM would answer unevenly.",
         "Compiled with an ordinary clang. Vortex's own compiler also splits and joins threads at every if; here a kernel says where with IF_LANES.",
         "What the advice predicts is a rough guess on this design: of the 4 rewritten kernels here, 1 landed inside its range, 2 did better and 1 worse."]


def prepare(root):
    """Write the headers Vortex makes from its settings files, with its own script."""
    out = Path(root) / "gen"
    out.mkdir()
    for name, more in (("VX_config", []), ("VX_types", ["--resolved"])):
        for suffix, kind in ((".vh", "verilog"), (".h", "cpp")):
            got = subprocess.run([sys.executable, "-I", "ci/gen_config.py", "--config", f"{name}.toml", "--format", kind, "--output", str(out / (name + suffix)), *more],
                                 cwd=root, env={**os.environ, "XLEN": "32"}, capture_output=True, text=True, timeout=60)
            if got.returncode:
                raise RuntimeError(f"Vortex's gen_config.py failed: {got.stderr.strip()[-300:]}")


def load(path, function, inputs, threads):
    """A kernel file (kernel.h says how to write one), as Vortex's memory and the register writes that start it."""
    if inputs or threads:
        raise ValueError("A Vortex kernel says its own sizes, in INPUT, OUTPUT and LAUNCH.")
    p = program.compiled(path, [program.HERE, ROOT / "sw/kernel/include", ROOT / "gen"])
    if function and function != p["function"]:
        raise ValueError(f"{Path(path).name} launches {p['function']}, not {function}.")
    memory = bytes(program.BASE) + p["image"]
    return {"memories": {"vortex_run.mem": memory, "vortex_run.launch": program.registers(p)}, "rows": p["rows"], "function": p["function"],
            "inputs": {"blocks": p["blocks"], "threads": p["threads"]}, "generated": True, "check": ["vortex_run.mem", "vortex_run.outside"], "program": p, "path": str(path)}


def check(loaded, dumps):
    """Whether the arrays hold what the same kernel gives on this computer: None, or what is wrong."""
    p, memory = loaded["program"], dumps["vortex_run.mem"].tobytes()
    if dumps["vortex_run.outside"][0]:
        return "The kernel used an address outside the memory."
    if p["together"]:
        return None
    want = program.reference(loaded["path"], p)
    for n, a in p["arrays"].items():
        if (got := program.array_of(memory, a, 0)) != want[n]:
            at = next(i for i in range(0, len(got), 4) if got[i:i + 4] != want[n][i:i + 4])
            return f"{n}[{at // 4}] is {got[at:at + 4][::-1].hex()} and should be {want[n][at:at + 4][::-1].hex()}."
    return None


def answer(loaded, dumps):
    memory = dumps["vortex_run.mem"].tobytes()
    return {n: program.array_of(memory, a, 0).hex() for n, a in sorted(loaded["program"]["arrays"].items()) if a["section"] == "out"}


def forms(path, function):
    """What clang makes of a kernel on its way to instructions, for ../../forms.py."""
    from . import compiler
    return compiler.forms(path, function, [program.HERE, ROOT / "sw/kernel/include", ROOT / "gen"])
