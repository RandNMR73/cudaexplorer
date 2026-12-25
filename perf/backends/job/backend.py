"""One job on many devices, joined from a recording of each: who holds up the others, what exchanging data costs, what to fix first. Nothing runs, so it is free. See docs/PERF_JOB.md."""
from __future__ import annotations

import sys
from pathlib import Path

JOB = Path(__file__).resolve().parents[3] / "job"
if str(JOB) not in sys.path:
    sys.path.append(str(JOB))
from backends import Ready, Request  # noqa: E402

TITLE = "A job on many devices"
SUFFIXES = (".job",)


def ready() -> Ready:
    return Ready(True)


def targets() -> list[dict]:
    return [{"id": "file", "name": "the devices the recordings came from", "source": "recorded"}]


def why(request: Request) -> dict:
    import job_answer
    import job_file
    if request.inputs or request.threads or request.function:
        raise ValueError("A saved job has already run, so it takes no function, inputs or threads.")
    return job_answer.to_record(job_file.Job(request.path).doc, request.path.name, job_answer.digest_of([request.path]))


def closer(kept) -> list[dict]:
    file = kept["request"].get("file")
    return [{"text": "Every device and step, the links between them, and the ranks that matter over time", "command": f"python3 explorer.py job {file}", "page": {"page": "job", "path": file}}] if file else []
