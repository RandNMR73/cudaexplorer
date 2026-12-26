"""The job page's calls. The last few jobs stay open here."""
from __future__ import annotations

import base64
import collections
import secrets
import sys
import threading
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.append(str(HERE))
import job_view as view  # noqa: E402
from job_file import Job, Refused  # noqa: E402

OPEN: collections.OrderedDict = collections.OrderedDict()
LOCK = threading.Lock()
EXAMPLES = HERE.parent / "perf/backends/manydevices/planted"
TITLES = {"slow": "One slow device of eight", "link": "One slow link in a ring", "machine": "One slow machine of two", "uneven": "Another rank late in each step", "many": "64 GPUs on 8 machines"}


def keep(path, ident=None) -> dict:
    job = Job(path)
    ident = ident or secrets.token_urlsafe(6)
    with LOCK:
        OPEN[ident] = job
        OPEN.move_to_end(ident)
        while len(OPEN) > 4:
            OPEN.popitem(last=False)
    return {"id": ident, "name": Path(path).name, **view.page(job.doc)}


def held(body) -> Job:
    with LOCK:
        job = OPEN.get(str(body.get("id")))
    if not job:
        raise Refused("This job is no longer open. Open it again.")
    return job


def state(_):
    return {"examples": [{"id": k, "title": t} for k, t in TITLES.items() if (EXAMPLES / f"{k}.job").is_file()]}


def opened(body):
    """{example} or {path} of a .job file on this computer."""
    if body.get("example"):
        if body["example"] not in TITLES:
            raise Refused("There is no such example.")
        return keep(EXAMPLES / f"{body['example']}.job")
    path = Path(str(body.get("path") or ""))
    if not path.is_absolute() or path.suffix != ".job" or not path.is_file():
        raise Refused("Give the whole path of a .job file. Make one from a folder of recordings with: python3 explorer.py job FOLDER")
    return keep(path)


def grid(body):
    """{id, measure}: base64 of 32-bit floats, in µs, a row for each device."""
    return {"measure": body.get("measure"), "data": base64.b64encode(held(body).grid(str(body.get("measure")))).decode()}


def lines(body):
    """{id, loop, step, ranks}: what up to 12 ranks did in one step."""
    job, ranks = held(body), body.get("ranks")
    if not isinstance(ranks, list) or not all(type(r) is int for r in ranks) or type(body.get("step")) is not int:
        raise Refused("Give a step, and a list of ranks.")
    out, why = [], []
    for r in ranks[:12]:
        try:
            out.append(job.timeline(r, body.get("loop"), body["step"]))
        except Refused as err:
            why.append(str(err))
    return {"loop": body.get("loop"), "step": body["step"], "ranks": out, "why": why}


API = {"state": state, "open": opened, "grid": grid, "lines": lines}
