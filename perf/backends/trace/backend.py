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
