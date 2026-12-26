"""Writes the page's examples and the backend's planted cases into perf/backends/manydevices/planted, from the made-up jobs of make.py: python3 job/planted/examples.py"""
from __future__ import annotations

import json
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent), str(HERE.parents[1] / "perf")]
import job_file  # noqa: E402
import job_merge as merge  # noqa: E402
import make  # noqa: E402

OUT = HERE.parents[1] / "perf/backends/manydevices/planted"
WHAT = {"slow": "a2", "work": "a3", "uneven": "a4", "link": "a6", "batches": "b3", "moving": "b1", "machine": "d1", "many": "b2"}


def write(name, case, broken):
    with tempfile.TemporaryDirectory() as at:
        at = Path(at)
        j = make.case(case, broken)
        (make.write_torch if case == "b2" else make.write_log)(j, at)
        files, bad = merge.gather(sorted(p for p in at.iterdir() if p.is_file()), at / "parts")
        assert not bad, bad
        job_file.write(OUT / f"{name}.job", merge.merge(files, {"links": {"inside a machine": {"bytes_per_second": 25e9, "source": "made up"}}} if case == "a6" else {}))


if __name__ == "__main__":
    OUT.mkdir(parents=True, exist_ok=True)
    for n, c in WHAT.items():
        write(n, c, True)
        write(f"{n}_fixed", c, False)
    print(json.dumps({p.name: p.stat().st_size for p in sorted(OUT.glob("*.job"))}))
