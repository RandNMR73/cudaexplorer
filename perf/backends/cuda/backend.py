"""NVIDIA GPUs: why a CUDA kernel is slow, from a plain run, timed waits and one traced warp in the person's own
CUDA Explorer studio. See docs/PERF_GPU.md."""
from __future__ import annotations

import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))
from backends import Ready, Request  # noqa: E402

TITLE = "NVIDIA GPU (Modal)"
SUFFIXES = (".cu",)
PROGRAMS = True
CARDS = {"L4": 0.74, "RTX-PRO-6000": 3.39}     # dollars an hour from `modal billing rates`, 2026-12-23
COST = ("about 1 to 2 cents for a kernel on an L4 ($0.74 an hour while it works, and about 6 cents an hour for the studio until it has been idle "
        "for 3 minutes). A whole program is run four times, which costs what those runs take and at most about 31 cents. Billed to the Modal workspace {workspace}")


def ready() -> Ready:
    import cuda_studio
    if not cuda_studio.shutil.which("uv"):
        return Ready(False, "It needs uv to reach your studio.", "Install uv (https://docs.astral.sh/uv), then run: uv run deploy.py")
    if not cuda_studio.installation():
        return Ready(False, "NVIDIA's compiler and cards need Linux, so this uses a studio in your own Modal account, and there is none yet.",
                     "Run: uv run deploy.py (it costs a few cents; docs/modal.md)")
    # the workspace is named because a shared one, such as a lab's, can be the signed-in one
    return Ready(True, cost=COST.format(workspace=cuda_studio.installation().parent.parent.name))


def targets() -> list[dict]:
    return [{"id": card, "name": f"NVIDIA {card.replace('-', ' ')}, ${rate:.2f} an hour", "source": "measured"} for card, rate in CARDS.items()]


def why(request: Request) -> dict:
    if request.command:
        import cuda_program
        return cuda_program.why(request, next(iter(CARDS)))
    import cuda_run
    return cuda_run.why(request, next(iter(CARDS)))


def prove(slow, fixed, case) -> dict:
    if case.get("run"):
        import cuda_program
        return cuda_program.prove(slow, fixed, case, next(iter(CARDS)))
    import cuda_run
    return cuda_run.prove(slow, fixed, case, next(iter(CARDS)))
