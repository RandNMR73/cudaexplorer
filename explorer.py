#!/usr/bin/env python3
"""Finds out why code is slow, and shows what a processor or GPU does with it. It runs on this computer, and what costs money asks first.

The common tasks, each with an example. Every command works from any folder when explorer.py is given with its path.

    See where a program's time goes      python3 explorer.py why train.py
      in any language, with arguments    python3 explorer.py why --run ./server --port 8000
    See why one function is slow         python3 explorer.py why sum.c:dot
    Make it faster, with proof           python3 explorer.py optimize sum.c:dot --check 'python3 test.py'
    Hold it against the run before       python3 explorer.py compare
    Open the pages                       python3 explorer.py

A whole program can be started twice: put --once after `why` if it sends, writes, deletes or charges for anything.

Why is it slow
    python3 explorer.py why FILE[:FUNCTION]   what limits a function or a program, on any hardware in perf/backends (docs/PERF.md, docs/PERF_WHOLE.md)
    python3 explorer.py history | compare | hardware    the saved answers, two of them side by side, and what can be explained here
    python3 explorer.py query 'SELECT ...'    one question in SQL about a saved answer or a timeline file
    python3 explorer.py flame [ID]            where memory and time went in a whole program, by path of calls (docs/PERF_WHOLE.md)
    python3 explorer.py next | optimize | try | attempts | goals | limit | finish    make it faster step by step, up to the hardware's limit, each gain checked and timed (docs/OPTIMIZE.md)
    python3 explorer.py causal | scaling | sweep | experiments    what a faster line, more threads, larger input or another setting would change (docs/PERF_CAUSAL.md)
    python3 explorer.py record --run COMMAND  a light recorder in a program for as long as it runs, into a history (docs/PERF_ALWAYS.md)
    python3 explorer.py history --runs | --top    what was recorded: programs and versions, or the functions that took most
    python3 explorer.py guard --against main --run COMMAND    exit with 3 when this version is slower, with the reason (--json)
    python3 explorer.py bisect --good COMMIT --run COMMAND    find the commit that made a program slower
    python3 explorer.py timeline FILE         every SM, warp or thread over time, what ended each wait, and what set the run's length (docs/TIMELINE.md)
    python3 explorer.py job FOLDER            one job on many GPUs, chips or processes: who holds up the others, exchanges, links, what to fix first (docs/PERF_JOB.md)
    python3 explorer.py launch FILE [VIEW]    inside one launch of a CUDA kernel: warps, lanes, memory, caches, registers, units, slots (docs/LAUNCH.md)
    python3 explorer.py roofline FILE.c       whether arithmetic or memory limits it, how far it is from that limit, and what to go after next (docs/ROOFLINE.md)
    python3 explorer.py data FILE             which data a program waits for, by variable and field, and what another layout would do (docs/LAYOUT.md)
    python3 explorer.py layout FILE           every struct's offsets, holes and cache lines, and a better order. Runs nothing
    python3 explorer.py parallel FILE:LINE    whether the turns of a loop depend on each other, for the inputs that run

One function on this Mac's processor
    python3 explorer.py bench FILE            compile, model and run it here, as text (--json, --metric)
    python3 explorer.py across FILE           one kernel over 35 AMD, Intel, ARM and RISC-V chips: --run checks each result, --list, --json
    python3 explorer.py cycles FILE[:FUNCTION]    a loop cycle by cycle: what each instruction waited for, and what limits it (docs/CPU_DEEP.md)
    python3 explorer.py memory FILE[:FUNCTION]    every load and store: steps, lines, reuse, lines two threads both write
    python3 explorer.py core [CHIP] [FILE:FUNCTION]    inside a processor core, front end to retirement, and where every slot of a loop went (docs/CORE.md)
    python3 explorer.py cache [FILE[:FUNCTION]]     a chip's caches, TLBs and memory, and why a call's loads miss in each (docs/CACHES.md)
    python3 explorer.py asm FILE.py           a Python file's bytecode, and the processor instructions that ran for each
    python3 explorer.py lower FILE            every form it takes on the way to the hardware: --list, --form ID, --pass N, --diff

Other hardware
    python3 explorer.py amd FILE.cl           build an OpenCL C or HIP kernel for AMD GPUs: registers, waves, assembly (--chip, --asm, --json)
    python3 explorer.py tt FILE.c             build, check and simulate a Tenstorrent kernel, as text (--units: which unit takes each instruction, and its waits)
    python3 explorer.py tt grid | core | noc | memory  a saved Tenstorrent report closely: every core, one core over time, the network, memory (docs/PERF_TT.md)
    python3 explorer.py embedded FILE --board pi5    the same for a Raspberry Pi or a microcontroller, without having one (docs/EMBEDDED.md)
    python3 explorer.py rtl                   follow a program through a hardware design, cycle by cycle (docs/PERF_RTL.md)
    python3 explorer.py chip                  design a chip from your own Verilog: check it, run its testbench, and what follows (docs/CHIP_SUITE.md), or change a
                                              small matrix accelerator and see what holds it up (docs/CHIP.md)
    python3 explorer.py tt-setup | amd-setup  fetch and build the simulator, once

Look it up
    python3 explorer.py isa 'fmla v0.4s, v1.4s, v2.4s'    any instruction: forms, bits, times, on every hardware with an isa/ folder (isa/FORMAT.md)
    python3 explorer.py chips [ID]            every unit of a chip: sizes, latencies, rates and limits, and where each number comes from (chips/FORMAT.md)
    python3 explorer.py ask 'add x4, x4, x5'  how long instructions take on this Mac, measured now, over a range of sizes if you like (docs/CHIPS.md)
    python3 explorer.py forensics             which die this chip is, and which of its units are switched off (--time, --json; docs/FORENSICS.md)

The pages
    python3 explorer.py                       start them all and open the CPU one (--port N, --no-browser)
    python3 explorer.py open FILE             open a .c, .cpp, .py, .cl or .hip file, starting the explorer if needed (--tt for Tenstorrent)
    python3 explorer.py start | status | stop | restart (status --json for other programs)

Each command has its own --help. Needs Python 3.9 or later and nothing else. Clang from Apple's tools is enough for the CPU one; Homebrew's llvm
adds llvm-mca and is what the AMD and Tenstorrent ones build with. NVIDIA GPUs have the recorded example, or your own studio.
"""
import re
import shlex
import sys
from pathlib import Path

FOLDER = {"why": "perf", "record": "perf", "guard": "perf", "bisect": "perf", "history": "perf", "compare": "perf", "hardware": "perf", "next": "perf", "optimize": "perf", "try": "perf", "attempts": "perf", "goals": "perf", "limit": "perf", "finish": "perf", "flame": "perf", "causal": "perf", "scaling": "perf", "sweep": "perf", "experiments": "perf", "query": "perf", "lower": "lower", "isa": "isa", "chips": "chips", "ask": "chips", "rtl": "perf", "chip": "chip", "embedded": "embedded", "forensics": "forensics", "timeline": "timeline", "launch": "launch", "job": "job", "roofline": "roofline", "layout": "layout", "data": "layout", "parallel": "layout"}.get((sys.argv[1:2] or [""])[0], "cpu")
ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / FOLDER))                                  # whose cli.py answers


class Pasteable:
    """stdout or stderr, with our own commands naming this file in full, so that what any part of the explorer prints works when it is pasted in any folder."""
    NAMED = re.compile(r"\bpython3 explorer\.py\b|(?<=usage: )explorer\.py\b")

    def __init__(self, stream):
        self.stream = stream

    def __getattr__(self, name):
        return getattr(self.stream, name)

    def write(self, text):
        self.stream.write(self.NAMED.sub(lambda _: f"python3 {shlex.quote(str(ROOT / 'explorer.py'))}", text))
        return len(text)


def commands() -> list:
    """Every command this file's text above names."""
    said = re.findall(r"^ +(?:\S.*? {2,})?python3 explorer\.py ([a-z][\w-]*(?: \| [a-z][\w-]*)*)", __doc__, re.M)
    return list(dict.fromkeys(w for x in said for w in x.split(" | ")))


def unknown(word) -> str:
    """What to say of a command there isn't, with the one that was probably meant."""
    import difflib
    file = word.split(":")[0]
    near = [f"why {shlex.quote(word)}"] if Path(file).is_file() else difflib.get_close_matches(word, commands(), 1, 0.6)
    meant = f"Did you mean: python3 explorer.py {near[0]}" if near else "To see why something is slow: python3 explorer.py why FILE"
    return f"There is no command {word}. {meant}\nAll of them: python3 explorer.py --help"


if FOLDER == "cpu":
    import control
if sys.argv[1:2] == ["tt"] and sys.argv[2:3] in (["grid"], ["core"], ["noc"], ["memory"]):
    import importlib

    sys.path.insert(0, str(Path(__file__).resolve().parent / "perf"))
    import backends
    backends.load("tt")

    def main():
        return importlib.import_module("perf_backend_tt.views").main(sys.argv[2:])
elif sys.argv[1:2] == ["chip"]:
    from chipsuite import cli

    def main():
        return cli.main(sys.argv[2:])
elif sys.argv[1:2] == ["rtl"]:
    import importlib

    import backends
    backends.load("rtl")

    def main():
        return importlib.import_module("perf_backend_rtl.cli").main(sys.argv[2:] or ["--help"])
elif sys.argv[1:2] in (["causal"], ["scaling"], ["sweep"], ["experiments"]):
    from gains import main
elif FOLDER == "cpu" and control.verb(sys.argv[1:]) in control.VERBS:
    main = control.main                                                 # starting and stopping needs none of the explorers
else:
    from cli import main  # noqa: E402

if __name__ == "__main__":
    if Path.cwd() != ROOT:
        sys.stdout, sys.stderr = Pasteable(sys.stdout), Pasteable(sys.stderr)
    if sys.argv[1:2] in (["--help"], ["-h"], ["help"]):
        print(__doc__.strip())
        raise SystemExit(0)
    if FOLDER == "cpu" and control.verb(sys.argv[1:]) not in ("", *commands()):
        raise SystemExit(unknown(control.verb(sys.argv[1:])))
    raise SystemExit(main(sys.argv[2:]) if sys.argv[1:2] == ["isa"] else main())
