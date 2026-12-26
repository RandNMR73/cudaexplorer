"""A job's summary as one file, NAME.job: a zip with job.json, the clocks, and a grid of devices by steps for each measure. So a page can take the grid it shows and leave the rest.
The part summaries stay beside it, and only the timeline of a rank needs them."""
from __future__ import annotations

import json
import sys
import zipfile
import zlib
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.append(str(HERE))
import job_merge as merge  # noqa: E402
from job_clock import Clocks  # noqa: E402
from job_merge import FORMAT, Refused  # noqa: E402,F401

MOST = 1 << 30                  # bytes one member may unpack to


def write(path, job) -> Path:
    """The same job gives the same bytes: no dates inside. The names of the parts are kept, and not their folder."""
    path, job = Path(path), dict(job)
    grid, clocks, files = job.pop("grid"), job.pop("clocks"), job.pop("files")
    beside = {k: Path(f).name for k, f in files.items()}
    made = path.with_name(path.name + ".new")
    with zipfile.ZipFile(made, "w", zipfile.ZIP_DEFLATED, compresslevel=3) as z:
        def put(name, data):
            z.writestr(zipfile.ZipInfo(name), data, zipfile.ZIP_DEFLATED, 3)
        put("job.json", json.dumps(job, separators=(",", ":")))
        put("clocks.json", json.dumps({**clocks, "files": beside}, separators=(",", ":")))
        for m, data in grid.items():
            put(f"grid/{m}", data)
    made.replace(path)
    return path


class Job:
    """An open one. `doc` is what job_answer.py works on."""

    def __init__(self, path):
        self.path = Path(path)
        try:
            self.doc = json.loads(self.take("job.json"))
        except (OSError, ValueError, KeyError, zipfile.BadZipFile, zlib.error) as err:
            raise Refused(f"{self.path.name} is not a job's summary, or it is damaged: {err}") from None
        if self.doc.get("format") != FORMAT:
            raise Refused(f"{self.path.name} was written by another version ({self.doc.get('format')!r}). Make it again: python3 explorer.py job FOLDER")
        self.lines = None

    def take(self, name) -> bytes:
        with zipfile.ZipFile(self.path) as z:
            if z.getinfo(name).file_size > MOST:
                raise ValueError(f"{name} is too large")
            return z.read(name)

    def grid(self, measure) -> bytes:
        """Microseconds as 32-bit floats, a row for each device in the order of `doc["devices"]`. Not a number: that device has no such step, or its detail was left out."""
        if measure not in merge.MEASURES:
            raise Refused(f"There is no measure {measure!r}. There are: {', '.join(merge.MEASURES)}.")
        return self.take(f"grid/{measure}")

    def timeline(self, rank, loop, step) -> dict:
        """One rank's step, from its part summary beside this file."""
        if self.lines is None:
            c = json.loads(self.take("clocks.json"))
            clocks = Clocks()
            clocks.of, clocks.to = {int(k): v for k, v in c["of"].items()}, c["to"]
            self.lines = merge.Loader({int(k): self.path.parent / Path(f).name for k, f in c["files"].items()}, self.doc["level"], 32), clocks
        loader, clocks = self.lines
        if rank not in loader.files:
            raise Refused(f"There is no recording of rank {rank}.")
        try:
            return merge.timeline(loader, clocks, rank, loop, step)
        except OSError:
            kept = next((r for r in (self.doc.get("when") or {}).get("ranks", []) if r["rank"] == rank and [self.doc["when"]["loop"], self.doc["when"]["step"]] == [loop, step]), None)
            if kept:
                return kept
            raise Refused(f"The summary of rank {rank} is no longer beside {self.path.name}, so only the timelines kept inside can be shown.") from None
