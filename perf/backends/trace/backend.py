"""What another tool saved: a timeline (what each unit did when, and which part held up the rest) or a profile (samples by function). Nothing runs, so it is
free. See docs/PERF_TRACE.md."""
from __future__ import annotations

import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))
from backends import Ready, Request  # noqa: E402

TITLE = "A timeline or profile another tool saved"
SUFFIXES = (".mkprof", ".json", ".txt", ".gz", ".pb", ".pprof", ".folded", ".collapsed", ".cpuprofile", ".speedscope", ".callgrind")
DEPTHS = [
    {"depth": 2, "names": r".", "state": "recorded", "can": "which stages took the time, who waited, and the hot functions and lines, from a file a maker's tool saved", "cannot": "why the work itself is slow: a timeline or a list of samples doesn't hold it",
     "do": "python3 explorer.py why FILE --on trace; docs/PERF_TRACE.md lists the formats and what to run in each tool", "next": "If the tool can also export counters or stall reasons, a backend can read those: perf/ADDING_HARDWARE.md",
     "proof": ["perf/backends/trace/tests/test_trace.py::Formats.test_any_chrome_trace", "perf/backends/trace/tests/test_samples.py::Samples.test_a_real_go_profile"]},
]
ENERGY_NEEDS = 'power readings in the timeline, with their times. This one holds only what ran when'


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
    data = trace_read.unzipped(request.path)
    samples = trace_samples.read(request.path, data)
    return trace_samples.explain(samples, request.path) if samples else trace_stages.explain(trace_read.read(request.path, data), request.path)
