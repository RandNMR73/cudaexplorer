"""AMD GPUs: why a kernel is slow, from files rocprofv3 wrote on a machine with a card. See docs/PERF_AMD.md."""
from __future__ import annotations

from backends import Ready, Request

from . import amd_explain, amd_files

TITLE = "AMD GPU"
SUFFIXES = (".cl", ".hip")       # and a saved rocprofv3 .csv or code.json with `--on amd`, so nobody else's files are taken


def ready() -> Ready:
    """Reading what a card recorded needs nothing. Running a kernel needs a card or an emulator, and `why` says so."""
    return Ready(True)


def targets() -> list[dict]:
    return [{"id": "gfx9", "name": "AMD CDNA (MI200, MI300, MI350)", "source": "recorded"}, {"id": "gfx10", "name": "AMD RDNA (RX 7900, RX 9070)", "source": "recorded"}]


def why(request: Request) -> dict:
    if request.path.suffix.lower() in SUFFIXES:
        raise RuntimeError(f"{request.path.name} can't be run here, so nothing can say why it is slow: that needs an AMD card, or AMD's emulator, which isn't set up. "
                           f"Record it with rocprofv3 on a machine with a card and give this the .csv it writes, with --on amd. "
                           f"For its registers, waves and assembly: python3 explorer.py amd {request.path.name}")
    return amd_explain.record(amd_files.load(request.path), request.function, request.target)
