"""AMD GPUs: why a kernel is slow, from files rocprofv3 wrote on a machine with a card; and what a kernel does, from AMD's emulator.
See docs/PERF_AMD.md."""
from __future__ import annotations

from backends import Ready, Request

from . import amd_explain, amd_files, amd_run

TITLE = "AMD GPU"
SUFFIXES = (".cl", ".hip")       # and a saved rocprofv3 .csv or code.json with `--on amd`, so nobody else's files are taken


def ready() -> Ready:
    """Reading what a card recorded needs nothing. Running a kernel needs the emulator, and `why` says so when it isn't there."""
    return Ready(True)


def targets() -> list[dict]:
    chips = [{"id": c, "name": f"{x['label']} ({x['family']}), emulated: counts, no times", "source": "simulated"} for c, x in amd_run.amdcore.CHIPS.items()]
    return [{"id": "gfx9", "name": "AMD CDNA (MI200, MI300, MI350)", "source": "recorded"}, {"id": "gfx10", "name": "AMD RDNA (RX 7900, RX 9070)", "source": "recorded"}, *chips]


def why(request: Request) -> dict:
    if request.path.suffix.lower() not in SUFFIXES:
        return amd_explain.record(amd_files.load(request.path), request.function, request.target)
    gone = amd_run.amdemu.missing()
    if gone:
        raise RuntimeError(f"{request.path.name} can't be run here. Its time needs an AMD card: record it with rocprofv3 there and give this the .csv it writes, with --on amd. "
                           f"What it does, without times, needs {' and '.join(gone)}. For its registers, waves and assembly: python3 explorer.py amd {request.path.name}")
    return amd_run.record(request)
