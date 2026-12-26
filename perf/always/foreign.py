"""Other profilers' files in the history: pprof (Go, Parca, Pyroscope and Google Cloud Profiler give it), `perf script`, collapsed stacks (py-spy, async-profiler), speedscope, V8's
.cpuprofile and Callgrind. perf/backends/trace/trace_samples.py reads them; here every call path is kept, so that profiles of weeks can be searched and two versions compared."""
from __future__ import annotations

import gzip
import hashlib
import os
import sys
from collections import defaultdict
from pathlib import Path

from whole.names import LIBRARY_CODE

from .store import Refused
from .windows import by_place

MOST = 512 << 20


def reader():
    folder = str(Path(__file__).resolve().parents[1] / "backends/trace")
    if folder not in sys.path:
        sys.path.insert(0, folder)
    import trace_samples
    return trace_samples


def when(data) -> int | None:
    """pprof says when it was taken (field 9, ns); the others don't."""
    try:
        got = dict((k, v) for k, v in reader()._fields(data) if k in (9, 10))
    except Exception:           # noqa: BLE001  not a pprof file, whatever it is
        return None
    return got.get(9) // 10 ** 9 if isinstance(got.get(9), int) and 10 ** 18 < got[9] < 4 * 10 ** 18 else None


def read(file, each=None) -> dict:
    """{start, paths, spots, samples, tool, key}. each: ms that one sample stands for, for files that only count samples."""
    file, ts = Path(file), reader()
    try:
        raw = file.read_bytes()
        data = raw
        if raw[:2] == b"\x1f\x8b":
            with gzip.open(file) as f:
                data = f.read(MOST + 1)
        if len(data) > MOST:
            raise Refused(f"{file.name} is over {MOST >> 20} MB. Take a shorter profile.")
    except (OSError, EOFError) as err:
        raise Refused(f"{file} can't be read: {err}") from err
    kept = defaultdict(lambda: [0.0, 0])

    class Kept(ts.Samples):
        def add(self, cost, stack, thread=""):
            had = self.count
            super().add(cost, stack, thread)
            if self.count > had:
                k = kept[tuple(stack)]
                k[0] += cost
                k[1] += 1
    plain, ts.Samples = ts.Samples, Kept
    try:
        got = ts.read(file, data)
    except Exception as err:    # noqa: BLE001  a reader's own word for a bad file, or a fault from a file nobody expected
        raise Refused(f"{file.name} can't be read as a profile: {err}") from err
    finally:
        ts.Samples = plain
    if got is None or not kept:
        raise Refused(f"{file.name} isn't a profile this can read, or it holds no samples. It takes pprof, perf script, collapsed stacks, speedscope, .cpuprofile and Callgrind.")
    if got.unit == "s":
        by = 1e9
    elif each:
        by = each * 1e6
    else:
        raise Refused(f"{file.name} counts {got.unit}, not time. If those are samples, say how many ms each stands for: --each 10.")
    paths = []
    for stack, (cost, n) in kept.items():
        paths.append((round(cost * by), 0, n if got.unit == "s" else max(1, round(cost)), [frame(*f) for f in stack]))
    return {"start": when(data) or int(file.stat().st_mtime), "paths": paths, "spots": by_place(paths), "samples": sum(p[2] for p in paths), "tool": got.tool,
            "key": "file/" + hashlib.sha256(raw).hexdigest()}


def frame(name, file, line) -> tuple:
    library = not file or LIBRARY_CODE.search(file) or name.startswith("runtime.") or not os.path.splitext(file)[1]
    return name, file or "", int(line or 0), "library" if library else "own"


def piece(got) -> dict:
    """One profile as a piece for changed.py, without the history."""
    return {"amounts": {}, "slot": 0, "lines": got["spots"], "facts": {"samples": got["samples"], "tool": got["tool"]}}


def put(store, files, program=None, version="", labels=None, each=None) -> tuple:
    """(how many were new, how many were here already)"""
    new = old = 0
    for f in files:
        got = read(f, each)
        name = program or Path(f).name.split(".")[0]
        ok = store.put(got["key"][5:21], got["start"], name, version, labels, {}, {"samples": got["samples"], "tool": got["tool"], "from": Path(f).name}, got["paths"], got["spots"], key=got["key"])
        new, old = new + ok, old + (not ok)
    return new, old
