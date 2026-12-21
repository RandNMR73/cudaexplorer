"""torch's GPU modules a benchmarked or compared Run loads, loaded at the end of a local server's start.

The first time the driver loads one of torch's modules (a whole torch source file's kernels), it
spends 0.1 to 2.3 s on it and keeps the result in its JIT cache (CUDA_CACHE_PATH, by default
``~/.nv/ComputeCache``); from a filled cache the same module loads in about 0.05 s. On a rented
B200 (torch 2.12.1+cu132, driver 580.126.09) the first 13 modules below took 14.75 s in
all, each measured alone in a fresh process, and a benchmarked Run's first call paid them. It is
not a PTX JIT: torch ships sm_100 SASS in every one of its fatbins and no PTX, and the cost stayed
the same with CUDA_DISABLE_PTX_JIT=1.

The local server's prewarm (``backends.LocalGPU.prewarm``) runs each op below once on tiny
tensors, after the rest of its work (the prewarm run or the worker reserve) and once the reserve's
workers have started, so it delays and competes with none of that; if they are still starting
after 30 s, it does not start at all, and the server behaves as main. A Run never waits for it:
the first local GPU call steps it aside (``step_aside``), and it stops before its next op, so a
Run that comes early loads what it needs itself, as on main, and overlaps at most the one op in
flight (one module, or two for topk). Which of these modules a Run needs depends on what it asks
for: its benchmark, its inputs (``_run_buffers.zero_inputs`` zeroes each GPU input at the Run's
end, which loads fill), its seeds (an output seed such as ``{"fill": "zeros"}`` loads fill too)
and its compare (an ``expected`` compare judges on the GPU, ``_run_returns._judge``, with several
of these). A Run with none of them needs none, which is why the warm-up gives way rather than
making a Run wait.
The compare's modules come last (``_run_returns._judge``, which judges every Run that compares its
outputs with an earlier item's or with ``expected``). They were left to the Runs while a Run had to
wait for the whole warm-up, because on a B200 with an empty cache topk and torch.max over a dim
alone took 5.31 s; since a Run no longer waits for it, the first compared Run after a start paid
them for nothing: 225 and 304 ms on an RTX 5070 (sm_120) from a filled cache, against about 1 ms
for the same compare warm (a page's first Run after a server start). There the eight ops
below load nine modules in 235 ms of the start (5 to 75 ms an op, topk's two the 75), and after
them a first compare took 1.8 ms instead of 226 ms and loaded nothing more; the first 13 take 4 to
54 ms each. From an empty cache, as after a driver or torch change, an op can take seconds, and a
Run that does not compare can meet one in flight once. Where torch ships no SASS built for exactly
the GPU, a local server judges compares of up to 4M elements on the CPU, so there these eight serve
only larger ones.
The benchmark's rewrite check compares a write-only output's sampled rows on the host
(``_run_bench._host_rows``), since a Modal container has no warm-up and its first checked benchmark
paid for these modules there. The rest of the check still runs torch ops on the GPU: the outputs'
reset, the read-write outputs' start-state compare (``at_start`` in ``_run_bench._rewrite_verdict``)
and the judge (``_bench_verify``: its compare with the first launch or with ``expected``, and
``_sampled_skips`` where a row differs from the first launch).
"""
from __future__ import annotations

import contextlib
import threading
import time

# module -> the KernelBox calls that load it on a Run's path, in the warm-up's order. The
# fingerprint's ops (_run_bench._fp_coefs, _lsr and the sum in _torch_fingerprint) and the probe-row
# gather (_run_bench._probe_rows) load theirs only on a call that kernelbox._bytes_check's kernels do
# not serve: on a GPU where they are off, or a call that ran out of GPU memory.
RUN_MODULES = {
    "arange": "_run_bench._fp_coefs",
    "add": "_run_bench._fp_coefs",
    "multiply": "_run_bench._fp_coefs",
    "floor division": "_run_bench._lsr",
    "bitwise": "_run_bench._lsr",
    "sum": "_run_bench._torch_fingerprint, the checks' counts",
    "==/!=": "the benchmark checks",
    "any/all": "the benchmark checks",
    "nonzero": "the compare's picks (_run_returns)",
    "fill": "_run_buffers' zero writes, torch.full in _bench_check_prepare",
    "cat": "_run_repeat._RepeatJudge's one compare of a repeated Run's small outputs",
    "scatter/gather": "index_select of more than 16 rows: the verify sample's and the poison "
                      "checks' (_run_bench), and _probe_rows'",
    "copies and casts": "a sum over a bool mask (_run_bench._sampled_skips), .long(), .contiguous()",
    # the compare's own (_run_returns._judge and its helpers)
    "abs": "the differences, _rtol_part",
    "where": "the finite differences, _rtol_part, and the relative error's clamp_min (one module)",
    "ordered compare": "the fail mask's > (torch keeps >, <, >= and <= apart from == and !=)",
    "true division": "the relative error, _add_squares",
    "bitwise not": "~finite in the fail mask",
    "max over a dim": "the largest absolute and relative error and where each is, and an integer "
                      "output's largest difference (one module)",
    "argmax": "the argmax_row check of each row's largest element",
    "topk": "the worst elements, of a short row or of one that torch sorts (the same modules)",
}

# set by the first local GPU call: the warm-up stops before its next op
_STEP_ASIDE = threading.Event()
# on the prewarm's thread during its own run, which must not step the warm-up aside
_PREWARM_RUN = threading.local()


def _ops(torch, device):
    """module -> one op that loads it. The inputs are made on the host and copied up, which
    launches no kernel, so each op is the first use of its own module."""
    i64 = torch.arange(8, dtype=torch.int64).to(device)
    u8 = torch.arange(8, dtype=torch.uint8).to(device)
    flags = (torch.arange(8) % 2 == 0).to(device)
    # rows of 4 bytes picked by 64 indices: torch's index_select gathers (ScatterGatherKernel.cu)
    # above 16 indices and takes Indexing.cu's small-index kernel at 16 or fewer, and the probe
    # rows pick up to 1024
    rows = torch.zeros(1024, 4, dtype=torch.uint8).to(device)
    idx = torch.arange(0, 1024, 16).to(device)
    # the compare judges in float64
    f64 = torch.linspace(0.0, 1.0, 8, dtype=torch.float64).to(device)
    g64 = torch.linspace(1.0, 2.0, 8, dtype=torch.float64).to(device)
    return {
        "arange": lambda: torch.arange(8, dtype=torch.int64, device=device),
        "add": lambda: i64 + 1,
        "multiply": lambda: i64 * 3,
        "floor division": lambda: i64.div(2, rounding_mode="floor"),
        "bitwise": lambda: i64 & 1,
        "sum": lambda: torch.sum(i64, dim=0),
        "==/!=": lambda: u8 == u8,
        "any/all": lambda: flags.any(),
        "nonzero": lambda: torch.nonzero(flags),
        "fill": lambda: torch.full((4,), 255, dtype=torch.uint8, device=device),
        "cat": lambda: torch.cat([u8[:1], u8[-1:]]),
        "scatter/gather": lambda: rows.index_select(0, idx),
        "copies and casts": lambda: u8.long(),
        "abs": lambda: f64.abs(),
        "where": lambda: torch.where(flags, f64, g64),
        "ordered compare": lambda: f64 > 0.5,
        "true division": lambda: f64 / g64,
        "bitwise not": lambda: ~flags,
        "max over a dim": lambda: torch.max(f64, 0),
        "argmax": lambda: torch.argmax(f64.view(2, 4), dim=1),
        "topk": lambda: torch.topk(f64, 4),
    }


def step_aside() -> None:
    """A local GPU call has come: the warm-up loads no further module. Never waits. The
    prewarm's own run, on its own thread, leaves the warm-up alone."""
    if not getattr(_PREWARM_RUN, "on", False):
        _STEP_ASIDE.set()


@contextlib.contextmanager
def prewarm_run():
    """Around the prewarm's own ``run_cubin_batch``: on this thread, ``step_aside`` does nothing
    until the block ends, by return or by exception. A Run on any other thread still steps the
    warm-up aside."""
    _PREWARM_RUN.on = True
    try:
        yield
    finally:
        _PREWARM_RUN.on = False


def warm_run_modules(device="cuda", log=None) -> dict:
    """Load RUN_MODULES on ``device`` in order, one op each, until a GPU call steps the warm-up
    aside -> ``modules`` (``{module: seconds}``), ``total_s``, and ``stepped_aside_before`` (the
    first module it left) or ``error`` (the rest are left to the Runs). ``log`` gets one line as
    each module begins. Never raises."""
    report: dict = {"modules": {}}
    t0 = time.monotonic()
    try:
        import torch
        # the CPU's ops are the tests' stand-in, with nothing to synchronize
        sync = torch.cuda.synchronize if torch.device(device).type == "cuda" else (lambda: None)
        ops = None
        for name in RUN_MODULES:
            if ops is None and not _STEP_ASIDE.is_set():     # a Run that came first meets no copies
                ops = _ops(torch, device)
            if _STEP_ASIDE.is_set():     # after the copies too: one that came meanwhile meets no op
                report["stepped_aside_before"] = name
                break
            if log is not None:
                log.info("torch warm-up begins %s", name)
            t = time.monotonic()
            ops[name]()
            sync()
            report["modules"][name] = round(time.monotonic() - t, 3)
    except Exception as exc:  # noqa: BLE001 - a warm-up never fails the start
        report["error"] = f"{type(exc).__name__}: {exc}"[:200]
    report["total_s"] = round(time.monotonic() - t0, 3)
    return report
