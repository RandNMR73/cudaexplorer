"""What another tool saved: a timeline (what each unit did when, and which part held up the rest) or a profile (samples by function). Nothing runs, so it is
free. See docs/PERF_TRACE.md."""
from __future__ import annotations

import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))
import record  # noqa: E402
from backends import Ready, Request  # noqa: E402

TITLE = "A timeline or profile another tool saved"
SUFFIXES = (".mkprof", ".json", ".txt", ".gz", ".pb", ".pprof", ".folded", ".collapsed", ".cpuprofile", ".speedscope", ".callgrind", ".csv", ".sqlite", ".pkl", ".pickle")
DEPTHS = [
    {"depth": 2, "names": r".", "state": "recorded", "can": "which stages took the time, who waited, why a GPU stood idle, what filled its memory, and the hot functions and lines, from a file a maker's tool saved", "cannot": "why the work itself is slow, unless the file holds counters (Nsight Compute's and rocprof's CSV): a timeline or a list of samples doesn't say",
     "do": "`python3 explorer.py why FILE --on trace`; docs/PERF_TRACE.md lists the formats and what to run in each tool. The readers for Nsight Systems' export and PyTorch's memory snapshot have only been tried on made-up files", "next": "If another tool can export counters or stall reasons, a backend can read those: perf/ADDING_HARDWARE.md",
     "proof": ["perf/backends/trace/tests/test_trace.py::Formats.test_any_chrome_trace", "perf/backends/trace/tests/test_samples.py::Samples.test_a_real_go_profile", "perf/backends/trace/tests/test_ml.py::Planted.test_every_answer_written_down_first_is_found", "perf/backends/trace/tests/test_counters.py::Planted.test_every_answer_written_down_first_is_found",
               "perf/backends/trace/tests/test_nsys.py::Planted.test_every_answer_written_down_first_is_found", "perf/backends/trace/tests/test_memory.py::Planted.test_every_answer_written_down_first_is_found"]},
]
ENERGY_NEEDS = 'power readings in the timeline, with their times. This one holds only what ran when'


def mine(path) -> bool | None:
    """A .csv is also what Tenstorrent's reports are, so it is taken only when its first lines are counters."""
    import ml_counters
    if path.suffix.lower() != ".csv":
        return None
    with path.open("rb") as f:
        return ml_counters.is_one(f.read(20000))


def ready() -> Ready:
    return Ready(True)


def targets() -> list[dict]:
    return [{"id": "file", "name": "the machine the file came from", "source": "recorded"}]


def why(request: Request) -> dict:
    import trace_read
    import trace_samples
    import trace_stages
    if request.inputs or request.threads or request.function:
        raise ValueError("A saved recording has already run, so it takes no function, inputs or threads.")
    import ml_nsys
    if ml_nsys.is_one(request.path):
        return recorded_program(request.path, None)
    data = trace_read.unzipped(request.path)
    import plain_pickle
    if plain_pickle.is_one(data):
        import ml_memory
        try:
            return ml_memory.explain(data, request.path)
        except ml_memory.NotASnapshot as err:
            raise trace_read.NotATrace(str(err)) from None
    got = recorded_program(request.path, data)
    if got is not None:
        return got
    import ml_counters
    if ml_counters.is_one(data):
        try:
            return ml_counters.explain(ml_counters.read(request.path, data), request.path)
        except ml_counters.BadCounters as err:
            raise trace_read.NotATrace(str(err)) from None
    if data[:5000].count(b"Hitcount") or b"Instruction_Comment" in data[:5000]:
        raise trace_read.NotATrace(f"{request.path.name} is a thread trace or samples of rocprofv3. The AMD reader takes it: python3 explorer.py why {request.path.name} --on amd")
    samples = trace_samples.read(request.path, data)
    if samples:
        return trace_samples.explain(samples, request.path)
    rec = trace_stages.explain(trace_read.read(request.path, data), request.path)
    import ml_torch
    if ml_torch.is_one(data):                   # PyTorch without work on a GPU
        rec["answer"] = record.unsaid(rec["unexplained"]) + rec["answer"]
    return rec


def recorded_program(path, data) -> dict | None:
    """The record of a GPU program that a machine learning or GPU profiler saved, or None when the file is something else or holds no GPU work."""
    import gc

    import ml_explain
    import ml_nsys
    import ml_torch
    import trace_read
    if data is not None and not ml_torch.is_one(data):
        return None
    on = gc.isenabled()
    gc.disable()            # millions of small objects, none of them garbage: looking through them again and again takes most of the time
    try:
        run = ml_nsys.read(path) if data is None else ml_torch.read(ml_torch.parse(data))
        return ml_explain.explain(run, path) if run.work else None
    except ml_nsys.BadExport as err:
        raise trace_read.NotATrace(str(err)) from None
    except (ValueError, KeyError, TypeError, AttributeError, ArithmeticError, RecursionError) as err:
        raise trace_read.NotATrace(f"{Path(path).name} is damaged: {type(err).__name__}: {err}") from err
    finally:
        if on:
            gc.enable()
