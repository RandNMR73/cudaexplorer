#!/usr/bin/env python3
"""The kernel explorers on this computer: CPU (built and run here), AMD GPUs (built here, run in AMD's emulator), Tenstorrent (built here,
run in Tenstorrent's simulator) and NVIDIA GPUs (the recorded example, or your own studio).

    python3 explorer.py                       start them all and open the CPU one
    python3 explorer.py open FILE             open a .c, .cpp, .py, .cl or .hip file, starting the explorer if needed (--tt for Tenstorrent)
    python3 explorer.py bench FILE            compile, model and run it here, as text (--json, --metric)
    python3 explorer.py across FILE           one kernel over 35 AMD, Intel, ARM and RISC-V chips: --run checks each result, --list, --json
    python3 explorer.py cycles FILE[:FUNCTION]    a loop cycle by cycle: what each instruction waited for, and what limits it (docs/CPU_DEEP.md)
    python3 explorer.py memory FILE[:FUNCTION]    every load and store: steps, lines, reuse, lines two threads both write
    python3 explorer.py core [CHIP] [FILE:FUNCTION]    inside a processor core, front end to retirement, and where every slot of a loop went (docs/CORE.md)
    python3 explorer.py cache [FILE[:FUNCTION]]     a chip's caches, TLBs and memory, and why a call's loads miss in each (docs/CACHES.md)
    python3 explorer.py lower FILE            every form it takes on the way to the hardware: --list, --form ID, --pass N, --diff
    python3 explorer.py tt FILE.c             build, check and simulate a Tenstorrent kernel, as text (--units: which unit takes each instruction, and its waits)
    python3 explorer.py tt grid | core | noc | memory  a saved Tenstorrent report closely: every core, one core over time, the network, memory (docs/PERF_TT.md)
    python3 explorer.py amd FILE.cl           build an OpenCL C or HIP kernel for AMD GPUs: registers, waves, assembly (--chip, --asm, --json)
    python3 explorer.py tt-setup              fetch and build ttsim, once
    python3 explorer.py why FILE[:FUNCTION]   say what limits a function on any hardware in perf/backends (docs/PERF.md)
                                              the page /profile/ shows every saved answer, and runs programs (docs/PERF_WHOLE.md)
    python3 explorer.py flame [ID]                        where memory and time went in a whole program, by path of calls
    python3 explorer.py next | optimize | try | attempts | goals | finish    make it faster step by step, each gain checked and timed (docs/OPTIMIZE.md)
    python3 explorer.py timeline FILE         every SM, warp or thread over time, what ended each wait, and what set the run's length (docs/TIMELINE.md)
    python3 explorer.py launch FILE [VIEW]    inside one launch of a CUDA kernel: warps, lanes, memory, caches, registers, units, slots (docs/LAUNCH.md)
    python3 explorer.py history | compare | hardware    its saved answers, two of them side by side, and what it can run on
    python3 explorer.py record --run COMMAND  run a program for as long as you like with a light recorder in it (docs/PERF_ALWAYS.md)
    python3 explorer.py history --runs | --top    what was recorded: programs and versions, or the functions that took most
    python3 explorer.py guard --against main --run COMMAND    exit with 3 when this version is slower, with the reason (--json)
    python3 explorer.py bisect --good COMMIT --run COMMAND    find the commit that made a program slower
    python3 explorer.py rtl                   follow a program through a hardware design, cycle by cycle (docs/PERF_RTL.md)
    python3 explorer.py chip                  change a small matrix accelerator, run it, and see what holds it up (docs/CHIP.md)
    python3 explorer.py embedded FILE --board pi5    the same for a Raspberry Pi or a microcontroller, without having one (docs/EMBEDDED.md)
    python3 explorer.py forensics             which die this chip is, and which of its units are switched off (--time, --json; docs/FORENSICS.md)
    python3 explorer.py isa 'fmla v0.4s, v1.4s, v2.4s'    look up any instruction: forms, bits, times, on every hardware with an isa/ folder (isa/FORMAT.md)
    python3 explorer.py chips [ID]            every unit of a chip: sizes, latencies, rates and limits, and where each number comes from (chips/FORMAT.md)
    python3 explorer.py ask 'add x4, x4, x5'  how long instructions take on this Mac, measured now, over a range of sizes if you like (docs/CHIPS.md)
    python3 explorer.py start | status | stop | restart (status --json for other programs)

Needs Python 3.9 or later and nothing else. Clang from Apple's tools is enough for the CPU one; Homebrew's llvm adds llvm-mca
and is what the AMD and Tenstorrent ones build with.
"""
import sys
from pathlib import Path

FOLDER = {"why": "perf", "record": "perf", "guard": "perf", "bisect": "perf", "history": "perf", "compare": "perf", "hardware": "perf", "next": "perf", "optimize": "perf", "try": "perf", "attempts": "perf", "goals": "perf", "finish": "perf", "flame": "perf", "lower": "lower", "isa": "isa", "chips": "chips", "ask": "chips", "rtl": "perf", "chip": "perf", "embedded": "embedded", "forensics": "forensics", "timeline": "timeline", "launch": "launch"}.get((sys.argv[1:2] or [""])[0], "cpu")
sys.path.insert(0, str(Path(__file__).resolve().parent / FOLDER))       # whose cli.py answers

if FOLDER == "cpu":
    import control
if sys.argv[1:2] == ["tt"] and sys.argv[2:3] in (["grid"], ["core"], ["noc"], ["memory"]):
    import importlib

    sys.path.insert(0, str(Path(__file__).resolve().parent / "perf"))
    import backends
    backends.load("tt")

    def main():
        return importlib.import_module("perf_backend_tt.views").main(sys.argv[2:])
elif sys.argv[1:2] in (["rtl"], ["chip"]):
    import importlib

    import backends
    backends.load("rtl")

    def main():
        return importlib.import_module("perf_backend_rtl." + {"rtl": "cli"}.get(sys.argv[1], sys.argv[1])).main(sys.argv[2:] or ["--help"])
elif FOLDER == "cpu" and control.verb(sys.argv[1:]) in control.VERBS:
    main = control.main                                                 # starting and stopping needs none of the explorers
else:
    from cli import main  # noqa: E402

if __name__ == "__main__":
    raise SystemExit(main(sys.argv[2:]) if sys.argv[1:2] == ["isa"] else main())
