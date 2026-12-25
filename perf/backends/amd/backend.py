"""AMD GPUs: why a kernel is slow, from files rocprofv3 wrote on a machine with a card; and what a kernel does, from AMD's emulator.
See docs/PERF_AMD.md."""
from __future__ import annotations

from backends import Ready, Request

from . import amd_explain, amd_files, amd_run

TITLE = "AMD GPU"
SUFFIXES = (".cl", ".hip", ".hsaco")       # and with `--on amd`, so nobody else's files are taken: a saved rocprofv3 .csv or code.json, and all that amdobj reads
ENERGY_NEEDS = "amd-smi's power or energy readings, taken on the machine with the card while the kernel ran, and a rocprofv3 recording of the same run. The recording holds no power, and the emulator has none"
DEPTHS = [
    {"depth": 4, "names": r"\b(instinct|mi ?[23]\d\d[ax]?|rx ?[79]\d{3}|gfx(9|10|11|12)\w*|cdna|rdna|radeon)\b", "state": "untested", "can": "causes by instruction and line, from files rocprofv3 wrote on the card",
     "cannot": "no cause was ever checked against a card here", "do": "record with rocprofv3 there (docs/PERF_AMD.md), then `python3 explorer.py why FILE --on amd`", "next": "One rocprofv3 recording with PC sampling from that card, of a program whose trouble is known",
     "proof": ["perf/backends/amd/tests/test_amd.py::Amd.test_real_samples_with_reasons"]},
    {"depth": 3, "names": r"\b(mi ?[23]\d\d[ax]?|rx ?(79|90)\d\d|gfx(90a|942|950|1100|1201))\b", "state": "simulated", "can": "what a kernel does and how many instructions run, in AMD's emulator", "cannot": "any time",
     "do": "`python3 explorer.py why KERNEL.cl --on amd --target gfx942`", "next": "A recording from a card", "proof": ["perf/backends/amd/tests/test_amd.py::Amd.test_a_kernel_in_the_emulator_explains_no_time"]},
]
# PROGRAMS stays unset: a whole program needs a real card and AMD's Linux driver, and nobody here has run one. docs/PERF_AMD.md says how it would go.
NOT_GRADED = "Its planted programs run in the emulator with the right results and the right sign, but the emulator has no times, so no cause was ever graded on a card."
BUILT = "Give the code object (.hsaco) that it builds, or a rocprofv3 recording. Nothing here can build it, so nobody has tried one."
LANGUAGES = [
    {"name": "OpenCL C", "state": "untested", "note": NOT_GRADED},
    {"name": "HIP", "state": "untested", "note": "One file with its kernels is built here and runs in the emulator. A program that uses ROCm's own headers has to be built with ROCm first."},
    {"name": "C++", "state": "untested", "note": NOT_GRADED + " It means Clang's own GPU functions (gpuintrin.h), without a GPU standard library."},
    {"name": "Rust", "state": "untested", "note": NOT_GRADED + " Rust calls this target unstable."},
    {"name": "MLIR", "state": "untested", "note": NOT_GRADED + " It takes one gpu.module, with buffers of fixed size."},
    {"name": "LLVM IR", "state": "untested", "note": "Built here by Clang and run in the emulator; there is no planted program."},
    {"name": "OpenMP offload", "state": "untested", "note": "Clang here builds the kernel but not a whole one: AMD's OpenMP library for the GPU comes with ROCm. Give the finished program."},
    {"name": "Triton", "state": "untested", "note": BUILT},
    {"name": "PyTorch", "state": "untested", "note": BUILT},
    {"name": "Fortran", "state": "untested", "note": BUILT},
    {"name": "Any whole program", "state": "no", "note": "Running one needs an AMD card and its Linux driver, and there is none. Record it there with rocprofv3 and give this the file."},
]


def ready() -> Ready:
    """Reading what a card recorded needs nothing. Running a kernel needs the emulator, and `why` says so when it isn't there."""
    return Ready(True)


def targets() -> list[dict]:
    chips = [{"id": c, "name": f"{x['label']} ({x['family']}), emulated: counts, no times", "source": "simulated"} for c, x in amd_run.amdcore.CHIPS.items()]
    return [{"id": "gfx9", "name": "AMD CDNA (MI200, MI300, MI350)", "source": "recorded"}, {"id": "gfx10", "name": "AMD RDNA (RX 7900, RX 9070)", "source": "recorded"}, *chips]


def why(request: Request) -> dict:
    if request.path.suffix.lower() in (".csv", ".json"):
        return amd_explain.record(amd_files.load(request.path), request.function, request.target)
    gone = amd_run.amdemu.missing()
    if gone:
        raise RuntimeError(f"{request.path.name} can't be run here. Its time needs an AMD card: record it with rocprofv3 there and give this the .csv it writes, with --on amd. "
                           f"What it does, without times, needs {' and '.join(gone)}. For its registers, waves and assembly: python3 explorer.py amd {request.path.name}")
    return amd_run.record(request)
