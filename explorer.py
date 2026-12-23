#!/usr/bin/env python3
"""The kernel explorers on this computer: CPU (built and run here), Tenstorrent (built here, run in Tenstorrent's simulator)
and GPU (the recorded example, or your own studio).

    python3 explorer.py                       start all three and open the CPU one
    python3 explorer.py open FILE             open a .c, .cpp or .py file, starting the explorer if needed (--tt for Tenstorrent)
    python3 explorer.py bench FILE            compile, model and run it here, as text (--json, --metric)
    python3 explorer.py lower FILE            every form it takes on the way to the hardware: --list, --form ID, --pass N, --diff
    python3 explorer.py tt FILE.c             build, check and simulate a Tenstorrent kernel, as text
    python3 explorer.py tt-setup              fetch and build ttsim, once
    python3 explorer.py why FILE[:FUNCTION]   say what limits a function on any hardware in perf/backends (docs/PERF.md)
    python3 explorer.py history | compare | hardware    its saved answers, two of them side by side, and what it can run on
    python3 explorer.py isa 'fmla v0.4s, v1.4s, v2.4s'    look up any ARM or x86 instruction: forms, bits, times (docs/CPU_ATLAS.md)
    python3 explorer.py start | status | stop (status --json for other programs)

Needs Python 3.10 or later and nothing else. Clang from Apple's tools is enough for the CPU one; Homebrew's llvm adds llvm-mca
and is what the Tenstorrent one builds with.
"""
import sys
from pathlib import Path

FOLDER = {"why": "perf", "history": "perf", "compare": "perf", "hardware": "perf", "lower": "lower"}.get((sys.argv[1:2] or [""])[0], "cpu")
sys.path.insert(0, str(Path(__file__).resolve().parent / FOLDER))       # whose cli.py answers

if sys.argv[1:2] == ["isa"]:
    sys.path.insert(0, str(Path(__file__).resolve().parent / "cpu/isa"))
    from tool import main  # noqa: E402
else:
    from cli import main  # noqa: E402

if __name__ == "__main__":
    raise SystemExit(main(sys.argv[2:]) if sys.argv[1:2] == ["isa"] else main())
