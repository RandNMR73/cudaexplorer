#!/usr/bin/env python3
"""The kernel explorers on this computer: CPU (built here, runs here) and GPU (the recorded example, or your studio).

    python3 explorer.py                       start both and open the CPU one
    python3 explorer.py open FILE.c           open a file in the CPU explorer, starting it if needed
    python3 explorer.py bench FILE.c          compile, model and run it here, as text (--json, --metric)
    python3 explorer.py status | stop

Needs Python 3.10 or later and nothing else. Clang from Apple's tools is enough to build; Homebrew's llvm adds llvm-mca.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "cpu"))

from cli import main  # noqa: E402

if __name__ == "__main__":
    raise SystemExit(main())
