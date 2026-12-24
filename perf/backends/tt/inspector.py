"""Names from tt-metal's Inspector, which writes them for every layer: it sits in the runtime, below TT-NN, tt-lang and the compilers.

- `kernels.yaml`, `programs_log.yaml`: the source file of each kernel, by program, and when it was compiled. On unless switched off
- `mesh_workloads_log.yaml`: the TT-NN operation behind each run id, with TT_METAL_INSPECTOR_LOG_RUNTIME_ENTRIES=1

Formats are those of tt-metal v0.84.0. The files are YAML that tt-metal writes line by line without quoting, so they are read that way too.
"""
from __future__ import annotations

import re
from bisect import bisect_right
from pathlib import Path

DEVICE_BITS = 10            # a run id in the device log is TT-NN's number shifted by this, plus the chip
ITS_OWN = re.compile(r"(^|/)tt_metal/(impl/dispatch|fabric)/")     # programs tt-metal runs for itself
SOURCES = (".cpp", ".cc", ".c", ".h", ".hpp")


def entries(path, kind) -> list[dict]:
    """The records of one kind. A kernel given as text and not as a file spills over many lines, which are skipped."""
    out, now = [], None
    try:
        text = Path(path).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return out
    for line in text.splitlines():
        if m := re.fullmatch(r"- (\w+):", line):
            now = {} if m[1] == kind else None
            if now is not None:
                out.append(now)
        elif now is not None and (m := re.fullmatch(r"    (\w+): (.*)", line)):
            now.setdefault(m[1], m[2].strip())
    return out


def short(name) -> str:
    """An operation's C++ type without its namespace, which is how reports write it."""
    return name.split("<")[0].rsplit("::", 1)[-1].strip()


def _whole(entry, *keys):
    try:
        return [int(entry[k]) for k in keys]
    except (KeyError, ValueError):
        return None


def names(log, folders) -> list[str]:
    """Gives runs without a name their operation, and runs without kernels theirs. Returns what to say about it."""
    here = next((d for f in folders for d in (f / "generated" / "inspector", f / "inspector", f) if (d / "kernels.yaml").is_file()), None)
    if here is None:
        return []
    programs, first = {}, {}        # id -> its kernels' files; id -> when its first kernel was ready
    for e in entries(here / "programs_log.yaml", "program_kernel_compile_finished"):
        if got := _whole(e, "id", "timestamp_ns"):
            source = e.get("source", "")
            programs.setdefault(got[0], []).append(source if source.endswith(SOURCES) and " " not in source else "a kernel given as text")
            first[got[0]] = min(got[1], first.get(got[0], got[1]))
    programs = {i: list(dict.fromkeys(k)) for i, k in programs.items() if not any(ITS_OWN.search(f) for f in k)}
    log.programs = len(programs)
    ops = sorted((t, w, r, short(e.get("name", ""))) for e in entries(here / "mesh_workloads_log.yaml", "runtime_entry")
                 if (got := _whole(e, "timestamp_ns", "mesh_workload_id", "runtime_id")) for t, w, r in [got])
    named = {r: (w, name) for _, w, r, name in ops}
    bare = [r for r in log.runs if r.id == 0]
    kernels = {}                    # workload -> files
    if ops and not bare:
        # TT-NN writes the operation down and then compiles its program on the same thread, so what is compiled next is its
        times = [t for t, *_ in ops]
        for i, files in programs.items():
            at = bisect_right(times, first[i]) - 1
            if at >= 0:
                kernels.setdefault(ops[at][1], []).extend(files)
    for run in log.runs:
        w, name = named.get(run.id >> DEVICE_BITS, (None, "")) if run.id else (None, "")
        if name and not run.op:
            run.op = name
            log.has.add("ops")
        if w in kernels and not run.kernels:
            run.kernels = {"": list(dict.fromkeys(kernels[w]))}
    if not bare or not programs:
        return []
    if len(programs) == 1:          # nothing else can have run
        for run in bare:
            run.kernels = {"": next(iter(programs.values()))}
        return []
    files = list(dict.fromkeys(Path(f).name for k in programs.values() for f in k))
    return [f"The program built {len(programs)} tt-metal programs, and the log doesn't say which run was which. Their kernels: {', '.join(files[:12])}{' and more' if len(files) > 12 else ''}."]
