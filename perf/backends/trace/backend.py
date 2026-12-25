"""A timeline another tool saved: what each unit did when, and which part held up the rest. Nothing runs, so it is free. See docs/PERF_TRACE.md."""
from __future__ import annotations

import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))
from backends import Ready, Request  # noqa: E402

TITLE = "A saved timeline"
SUFFIXES = (".mkprof", ".json", ".txt", ".gz")
ENERGY_NEEDS = 'power readings in the timeline, with their times. This one holds only what ran when'


def ready() -> Ready:
    return Ready(True)


def targets() -> list[dict]:
    return [{"id": "file", "name": "the machine the timeline came from", "source": "recorded"}]


def why(request: Request) -> dict:
    import trace_read
    import trace_stages
    if request.inputs or request.threads or request.function:
        raise ValueError("A saved timeline has already run, so it takes no function, inputs or threads.")
    return trace_stages.explain(trace_read.read(request.path), request.path)
