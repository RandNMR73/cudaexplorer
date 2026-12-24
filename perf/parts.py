"""One job made of many records: which part a record is, its steps, and numbers that merge in any order (perf/FORMAT.md, "Parts of a job").

Standard library only, Python 3.9.

    parts.here()                       this process's `part`, from what torchrun, mpirun, srun and others put in the environment
    parts.add(None, 1200)              a tally: count, total, min, max and a histogram, all whole numbers
    parts.merge(a, b)                  two tallies, or two dicts of them. merge(a, b) == merge(b, a), and grouping doesn't matter either
    parts.quantile(tally, 0.99)        (low, high): the true value is between them
"""
from __future__ import annotations

import os
import platform

CLOCKS = ("unix", "monotonic", "device", "none")
STEP_FROM = ("program", "counted")
RANK = ("RANK", "OMPI_COMM_WORLD_RANK", "PMIX_RANK", "PMI_RANK", "MV2_COMM_WORLD_RANK", "SLURM_PROCID")
WORLD = ("WORLD_SIZE", "OMPI_COMM_WORLD_SIZE", "PMI_SIZE", "MV2_COMM_WORLD_SIZE", "SLURM_NTASKS")
LOCAL = ("LOCAL_RANK", "OMPI_COMM_WORLD_LOCAL_RANK", "MPI_LOCALRANKID", "MV2_COMM_WORLD_LOCAL_RANK", "SLURM_LOCALID")
JOB = ("TORCHELASTIC_RUN_ID", "SLURM_JOB_ID", "PBS_JOBID", "LSB_JOBID")
FIELDS = ("job", "rank", "world", "local_rank", "device", "host", "process", "clock")


def _int(env, names):
    for n in names:
        try:
            v = int(env[n])
        except (KeyError, ValueError):
            continue
        if v >= 0:
            return v
    return None


def here(device=None, clock=None, env=None) -> dict:
    """This process as a part of a job. What the environment doesn't say is null, never guessed."""
    env = os.environ if env is None else env
    job = next((env[n] for n in JOB if env.get(n) and env[n] != "none"), None)
    return {"job": job, "rank": _int(env, RANK), "world": _int(env, WORLD), "local_rank": _int(env, LOCAL), "device": device,
            "host": platform.node().split(".")[0] or None, "process": os.getpid(), "clock": clock or {"kind": "none", "zero": None}}


def _whole(v, low=0):
    return isinstance(v, int) and not isinstance(v, bool) and v >= low


def problems(rec) -> list:
    """What is wrong with a record's `part` and `steps`; both are optional."""
    bad = []
    p = rec.get("part")
    if p is not None:
        if not isinstance(p, dict):
            return ["part must be an object"]
        bad += [f"part.{k} is missing" for k in FIELDS if k not in p]
        for k in ("rank", "local_rank", "process"):
            if p.get(k) is not None and not _whole(p[k]):
                bad.append(f"part.{k} must be a whole number or null")
        if p.get("world") is not None and not _whole(p["world"], 1):
            bad.append("part.world must be a whole number from 1, or null")
        elif p.get("world") is not None and _whole(p.get("rank")) and p["rank"] >= p["world"]:
            bad.append("part.rank must be below part.world")
        for k in ("job", "device", "host"):
            if p.get(k) is not None and (not isinstance(p[k], str) or not p[k]):
                bad.append(f"part.{k} must be a name or null")
        c = p.get("clock")
        if not isinstance(c, dict) or c.get("kind") not in CLOCKS or "zero" not in c:
            bad.append(f"part.clock needs a kind, one of {', '.join(CLOCKS)}, and zero")
        elif (c["kind"] == "none") != (c["zero"] is None) or c["zero"] is not None and not _whole(c["zero"]):
            bad.append("part.clock.zero must be whole nanoseconds, or null when kind is none")
    steps, seen = rec.get("steps", []), set()
    if not isinstance(steps, list):
        return bad + ["steps must be a list"]
    for i, s in enumerate(steps):
        w = f"steps[{i}]"
        gone = [k for k in ("step", "start", "end", "from", "source") if not isinstance(s, dict) or k not in s]
        if gone:
            bad.append(f"{w} needs {', '.join(gone)}")
            continue
        name = s.get("name")
        if name is not None and (not isinstance(name, str) or not name):
            bad.append(f"{w}.name must be the loop's name, or left out")
        elif not _whole(s["step"]) or (name, s["step"]) in seen:
            bad.append(f"{w}.step must be a whole number, once for each loop")
        else:
            seen.add((name, s["step"]))
        if s["from"] not in STEP_FROM:
            bad.append(f"{w}.from must be one of {', '.join(STEP_FROM)}")
        if not all(isinstance(s[k], (int, float)) and not isinstance(s[k], bool) for k in ("start", "end")) or not 0 <= s["start"] <= s["end"]:
            bad.append(f"{w} needs 0 <= start <= end")
    return bad


# ---- numbers that merge ----

def bucket(v: int) -> int:
    """The histogram's box for a whole number: exact below 16, then 8 boxes to each doubling, so a box is at most 12.5% wide.
    Frozen, with edges(): saved records hold these box numbers, and perf/moments fills the same boxes from C."""
    if v < 16:
        return v
    e = v.bit_length() - 4
    return e * 8 + (v >> e)


def edges(b: int) -> tuple:
    """The least and the most whole number in a box."""
    if b < 16:
        return b, b
    e = (b - 8) // 8
    m = b - e * 8
    return m << e, ((m + 1) << e) - 1


def add(t, v, n: int = 1) -> dict:
    """Tally `t` (None for an empty one) with `v` seen `n` times. Whole numbers only: nanoseconds, bytes, counts."""
    if not _whole(v) or not _whole(n, 1):
        raise ValueError(f"a tally takes whole numbers from 0, not {v!r} x {n!r}")
    if t is None:
        t = {"count": 0, "total": 0, "min": v, "max": v, "hist": {}}
    t["count"] += n
    t["total"] += v * n
    t["min"], t["max"] = min(t["min"], v), max(t["max"], v)
    b = str(bucket(v))
    t["hist"][b] = t["hist"].get(b, 0) + n
    return t


def is_tally(t) -> bool:
    return isinstance(t, dict) and "hist" in t and "count" in t


def merge(a, b):
    """Two tallies, or two dicts whose values merge. Neither is changed."""
    if a is None or b is None:
        return b if a is None else a
    if is_tally(a) and is_tally(b):
        h = dict(a["hist"])
        for k, n in b["hist"].items():
            h[k] = h.get(k, 0) + n
        return {"count": a["count"] + b["count"], "total": a["total"] + b["total"], "min": min(a["min"], b["min"]), "max": max(a["max"], b["max"]), "hist": h}
    if isinstance(a, dict) and isinstance(b, dict) and not is_tally(a) and not is_tally(b):
        out = dict(a)
        for k, v in b.items():
            out[k] = merge(out.get(k), v)
        return out
    raise ValueError("only tallies and dicts of tallies merge")


def quantile(t, q: float) -> tuple:
    """(low, high) around the q-th value, q from 0 to 1."""
    want, seen = max(1, min(t["count"], int(q * t["count"]) + (q * t["count"] % 1 > 0))), 0
    for b in sorted(map(int, t["hist"])):
        seen += t["hist"][str(b)]
        if seen >= want:
            lo, hi = edges(b)
            return max(lo, t["min"]), min(hi, t["max"])
    return t["min"], t["max"]
