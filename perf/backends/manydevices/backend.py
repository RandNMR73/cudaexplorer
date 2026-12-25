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
SAYS = {"needs": "a recording of every process or device of the job, in one folder", "can": "one job on many of them: who holds up the others and why, what exchanging data costs, which link is slow, and the most each fix could save",
        "do": "record every process or device into one folder, then: python3 explorer.py job FOLDER", "next": "docs/PERF_JOB.md lists what a real run on several GPUs should record, and job/capture.sh records it"}
DEPTHS = [
    {**SAYS, "depth": 2, "names": r"\btpu\b", "state": "recorded", "cannot": "what limits the work of one chip: explain its own recording for that. One real capture was read here, of 4 chips",
     "proof": ["job/tests/test_job.py::Planted.test_answers", "job/tests/test_job.py::Merging.test_any_order_and_any_grouping"]},
    {**SAYS, "depth": 2, "names": r"\b(nvidia|geforce|rtx|tesla|[ahlbv]\d00s?|gh200|gb200|l4|t4|instinct|mi\d{3}[ax]?)\b", "state": "untested",
     "cannot": "no recording of several real GPUs was read here yet, only made-up ones; nor what limits the work of one GPU: explain its own recording for that",
     "proof": ["job/tests/test_job.py::Planted.test_answers", "job/tests/test_job.py::Readers.test_nsight", "job/tests/test_job.py::Readers.test_rocm"]},
]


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
