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
ENERGY_NEEDS = "the card's own power readings for the time the program ran. A kernel is measured that way; a whole program isn't yet"
_L4 = {"depth": 4, "can": "causes by line and instruction, stages, and whole programs that use CUDA", "do": "`python3 explorer.py why FILE.cu`, which asks before it costs money",
       "proof": ["perf/backends/cuda/tests/test_cuda.py::Answers.test_real_replies_give_a_valid_record_with_the_right_cause"]}
DEPTHS = [
    {**_L4, "names": r"\bl4\b", "state": "measured", "cannot": "why PyTorch's own kernels are slow inside", "next": "Nothing deeper is written; docs/PERF_GPU.md says what is missing"},
    {**_L4, "names": r"\b(nvidia(?! (grace|vera)\b)|geforce|quadro|tesla|[rg]tx ?\d+|[abhpv][1238]00|a(10g|16|30|40|6000)|h20|gb ?\d{3}|gh ?\d{3}|t4|l40s?|blackwell|hopper|ada lovelace|ampere gpu|turing|rubin)\b", "state": "untested",
     "cannot": "it was tried on an L4 only, and other cards have other limits", "do": "a run on an L4 with --on cuda; or record on that machine and give a Chrome-format timeline, such as PyTorch's export_chrome_trace, to --on trace",
     "next": "Add the card to CARDS in perf/backends/cuda/backend.py and run its planted programs there, which costs money"},
]
PROGRAMS = True
CARDS = {"L4": 0.74}     # dollars an hour from `modal billing rates`, 2026-12-23
COST = ("about 1 to 2 cents for a kernel on an L4 ($0.74 an hour while it works, and about 6 cents an hour for the studio until it has been idle "
        "for 3 minutes). A whole program is run five times, which costs what those runs take and at most about 31 cents. Billed to the Modal workspace {workspace}")

# proven: a planted program's cause was named and its fix won an A/B run on the L4, 2026-12-23 (docs/PERF_GPU.md)
LANGUAGES = [
    {"name": "CUDA C++", "state": "proven", "note": "Single kernels are explained inside; a whole program down to the kernel and, built with -g, the launching line."},
    {"name": "PyTorch", "state": "proven", "note": "The Python line and the kernels it started. Why a kernel is slow inside isn't known."},
    {"name": "CuPy", "state": "proven", "note": "The fix won by more than was predicted."},
    {"name": "Numba", "state": "proven", "note": ""},
    {"name": "Warp", "state": "proven", "note": ""},
    {"name": "Triton", "state": "proven", "note": "Wrong on a short run of the same program, where the time before CUDA started wasn't counted yet."},
    {"name": "torch.compile", "state": "untested", "note": "It runs and the planted cause was named, but the planted fix saved only 5%, so the cause isn't confirmed. Compiled on one thread here."},
    {"name": "JAX", "state": "untested", "note": "It runs and the planted cause was named, but the planted fix was no faster, so the cause isn't confirmed."},
    {"name": "Anything else that uses CUDA (Julia, Rust, Fortran)", "state": "untested", "note": "The recorder is CUDA's own and doesn't depend on the language, but the container has only the ones above."},
    {"name": "Several GPUs (NCCL)", "state": "untested", "note": "Needs two cards. Its kernels are counted as transfer."},
]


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


def closer(kept) -> list[dict]:
    """Recorded launches of the kernel this answer is about, or how to record one. See docs/LAUNCH.md."""
    import importlib.util
    if "launch_api" not in sys.modules:
        spec = importlib.util.spec_from_file_location("launch_api", HERE.parents[2] / "launch/launch_api.py")
        sys.modules["launch_api"] = mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
    return sys.modules["launch_api"].closer(kept)


def prove(slow, fixed, case) -> dict:
    if case.get("run"):
        import cuda_program
        return cuda_program.prove(slow, fixed, case, next(iter(CARDS)))
    import cuda_run
    return cuda_run.prove(slow, fixed, case, next(iter(CARDS)))
