"""Tenstorrent: why a TT-NN or tt-metal program is slow, core by core. See docs/PERF_TT.md."""
from __future__ import annotations

from backends import Ready, Request

from . import chips

TITLE = "Tenstorrent (Wormhole, Blackhole)"
SUFFIXES = (".csv",)        # a saved report. Programs and bare-metal kernels are asked for with `--on tt`, so nobody else's files are taken


def ready() -> Ready:
    """Reading a saved report needs nothing. Running a program needs a card, and `why` says so if there is none."""
    return Ready(True)


def targets() -> list[dict]:
    from . import run
    here = run.cards()
    return [{"id": c.id, "name": f"Tenstorrent {c.name}", "source": "measured" if here else "recorded"} for c in chips.CHIPS.values()]


def why(request: Request) -> dict:
    from . import explain, logs, run
    path = request.path
    if path.suffix.lower() == ".csv" or path.is_dir():
        return explain.record(logs.load(path), request.function, inputs=dict(request.inputs))
    return run.why(request)


def prove(slow, fixed, case) -> dict:
    from . import run
    return run.prove(slow, fixed, case)
