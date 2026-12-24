"""Pretends to be TT-NN with a card, to test the remote run without one: every operation 'runs' the same made-up way.

What it writes has tt-metal's format and no meaning. remote.py is told it is a stand-in and prints no grade.
"""
import math
import os
import sys
import types
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
import made  # noqa: E402

bfloat16, bfloat8_b, int32, uint32 = "bfloat16", "bfloat8_b", "int32", "uint32"
TILE_LAYOUT, DRAM_MEMORY_CONFIG, L1_MEMORY_CONFIG = "tile", "dram", "l1"
MathFidelity = types.SimpleNamespace(LoFi=1, HiFi2=2, HiFi4=4)
OPS = []


class Any:
    """A descriptor: keeps what it was given."""
    def __init__(self, *a, **k):
        self.a = a
        self.__dict__.update(k)


CoreRange = CoreRangeSet = CoreGrid = WormholeComputeKernelConfig = ReaderConfigDescriptor = WriterConfigDescriptor = ComputeConfigDescriptor = Any
CBDescriptor = CBFormatDescriptor = ProgramDescriptor = SemaphoreDescriptor = Any


class KernelDescriptor(Any):
    SourceType = types.SimpleNamespace(SOURCE_CODE=1, FILE_PATH=0)


class CoreCoord:
    def __init__(self, x, y):
        self.x, self.y = x, y


class RuntimeArgs:
    def __init__(self):
        self.args = {}

    def __getitem__(self, x):
        return self.args.setdefault(x, {})


class Tensor:
    def __init__(self, dtype):
        self.dtype = dtype

    def buffer_address(self):
        return 4096


class Device:
    def compute_with_storage_grid_size(self):
        return CoreCoord(8, 8)

    def worker_core_from_logical_core(self, c):
        return CoreCoord(c.x + 1, c.y + 1)


class TensorAccessorArgs(Any):
    def get_compile_time_args(self):
        return [2]


class FastOperation:
    def __init__(self, name, device_op=None):
        self.python_fully_qualified_name, self.device_op = f"ttnn.{name}", device_op

    def __call__(self, *a, dtype=None, **k):
        if self.device_op:
            OPS.append(self.device_op)
        return Tensor(dtype or getattr(a[0], "dtype", None) or (a[0][0].dtype if isinstance(a[0], list) else bfloat16))


decorators = types.SimpleNamespace(FastOperation=FastOperation)
from_torch, to_torch = FastOperation("from_torch"), lambda t: __import__("torch").Fake()
add, multiply, bitwise_and = (FastOperation(n, "BinaryNgDeviceOperation") for n in ("add", "multiply", "bitwise_and"))
matmul, generic_op = FastOperation("matmul", "MatmulDeviceOperation"), FastOperation("generic_op", "GenericOpDeviceOperation")
sum = FastOperation("sum", "ReduceDeviceOperation")  # noqa: A001 - TT-NN's name
Shape = list


def allocate_tensor_on_device(shape, dtype, layout, device, memory):
    assert all(isinstance(n, int) and n > 0 for n in shape)
    return Tensor(dtype)


def deallocate(t):
    pass


def open_device(device_id):
    return Device()


def ReadDeviceProfiler(device):
    pass


def close_device(device):
    out = Path(os.environ["TT_METAL_PROFILER_DIR"]) / ".logs"
    log, noc = made.Log(out), os.environ.get("TT_METAL_DEVICE_PROFILER_NOC_EVENTS")
    waits, counters = os.environ.get("TT_METAL_PROFILER_SUM"), os.environ.get("TT_METAL_PROFILE_PERF_COUNTERS")
    for i, op in enumerate(OPS):
        t, run = 100_000 * i + 1000, 1024 * (i + 1)
        for x in range(1, 5):
            log.core((x, 1), t, t + 50_000, run=run, front=30_000 if waits else None, back=0 if waits else None, counters={"MATH_COUNTER": 15_000, "THREAD_STALLS_1": 0} if counters else None)
        if noc:
            made.trace(out, [made.event("READ", (x, 1), 1000 * k, (0, 0), 2048, run=run) for x in range(1, 5) for k in range(45)], run=run, op=op)
    made.names(out, [(1024 * (i + 1), op) for i, op in enumerate(OPS)])
    log.save()


assert math and os.environ.get("TT_METAL_PROFILER_DIR"), "the stand-in only runs under remote.py"
