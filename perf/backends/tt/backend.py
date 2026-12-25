"""Tenstorrent: why a TT-NN or tt-metal program is slow, core by core. See docs/PERF_TT.md."""
from __future__ import annotations

from backends import Ready, Request

from . import chips

TITLE = "Tenstorrent (Wormhole, Blackhole)"
SUFFIXES = (".csv",)        # a saved report. Programs and bare-metal kernels are asked for with `--on tt`, so nobody else's files are taken
ENERGY_NEEDS = "the card's own telemetry (tt-smi reads its power), logged beside the run with the time of each reading. The device log holds no power"
DEPTHS = [
    {"depth": 4, "names": r"tenstorrent|wormhole|blackhole|tensix|\b[np][13][05]0[a-d]?\b", "state": "untested", "can": "causes by core, kernel and operation, from the logs tt-metal writes", "cannot": "no cause was confirmed on a card; read from saved reports of real ones",
     "do": "`python3 explorer.py why REPORT.csv --on tt`, or --on tt --run COMMAND on a machine with a card", "next": "Run the planted programs of perf/backends/tt on a card",
     "proof": ["perf/backends/tt/tests/test_tt.py::Real.test_blackhole_matmul_and_the_other_clock"]},
]

ONCE = True                 # `why` starts a command one time, always
PROGRAMS = True             # `--run COMMAND`: the logs come from tt-metal, which every language below goes through
_SEEN = "Read from saved reports of real cards; no cause has been confirmed on a card."
LANGUAGES = [
    {"name": "TT-NN (Python)", "state": "untested", "note": f"{_SEEN} Names the operation, its kernels and, for a script, the Python line."},
    {"name": "TT-Metalium host (C++)", "state": "untested", "note": "Names the kernels. Programs that carry no id are told apart by time, checked on real logs with the ids removed."},
    {"name": "TT-Metalium kernels (C++)", "state": "untested", "note": "Time by core and RISC-V core, and by line where the kernel has DeviceZoneScopedN zones."},
    {"name": "TT-NN (C++)", "state": "untested", "note": "Like TT-NN in Python, without the calling line."},
    {"name": "tt-lang", "state": "untested", "note": "Names the thread; with TTLANG_AUTO_PROFILE=1 also the line of the program. Checked against tt-lang's source, not a log of it."},
    {"name": "Models through tt-mlir, TT-Forge or tt-xla (PyTorch, JAX, ONNX)", "state": "untested",
     "note": "They run as TT-NN operations, which are named. The model's line needs a report by `ttrt perf`, whose LOC column is read."},
    {"name": "Bare-metal kernels in tt/ (C, assembly)", "state": "no",
     "note": "They run in the simulator only, which checks what they compute. Its cycles are not a chip's, so there is no time to explain."},
]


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
    if request.command:
        return run.why(request)
    if path.suffix.lower() == ".csv" or path.is_dir():
        log = logs.load(path)
        logs.ttlang_lines(log, {f for r in log.runs for f, _ in r.calls if f.endswith(".py")})
        return explain.record(log, request.function, inputs=dict(request.inputs))
    return run.why(request)


def prove(slow, fixed, case) -> dict:
    from . import run
    return run.prove(slow, fixed, case)
