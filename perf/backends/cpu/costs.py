"""What each kind of work costs on this chip, measured here by calibrate.c and kept. Cycles are of a performance core."""
from __future__ import annotations

import json
import re
import statistics
import subprocess
import tempfile
from collections import defaultdict
from functools import lru_cache
from pathlib import Path

import collect

HERE = Path(__file__).resolve().parent
VERSION = 4


def _sysctl(name, default=""):
    got = subprocess.run(["/usr/sbin/sysctl", "-n", name], capture_output=True, text=True, timeout=5).stdout.strip()
    return got or default


@lru_cache(1)
def chip() -> dict:
    n = lambda k, d: int(_sysctl(k, str(d)))  # noqa: E731
    return {"name": _sysctl("machdep.cpu.brand_string", "Apple silicon"), "p": n("hw.perflevel0.physicalcpu", 4), "e": n("hw.perflevel1.physicalcpu", 0),
            "l1_kb": n("hw.perflevel0.l1dcachesize", 131072) >> 10, "l2_kb": n("hw.perflevel0.l2cachesize", 12 << 20) >> 10,
            "line": n("hw.cachelinesize", 128), "page": n("hw.pagesize", 16384), "os": _sysctl("kern.osproductversion")}


def measure(ms=25, rounds=3) -> dict:
    """Run the known loops and turn them into costs. The quickest of the rounds counts: other programs only ever add."""
    with tempfile.TemporaryDirectory(prefix="perf-cal-") as tmp:
        subprocess.run(["clang", "-O2", "-w", str(HERE / "calibrate.c"), "-o", f"{tmp}/cal"], check=True, capture_output=True, timeout=60)
        runs, seen = defaultdict(list), 1
        for turn in range(3 * rounds):
            if turn >= rounds and len(runs) >= seen:
                break
            out = subprocess.run([f"{tmp}/cal", "all", str(ms)], capture_output=True, text=True, timeout=120).stdout
            seen = len({x.split()[1] for x in out.splitlines()})
            for x in out.splitlines():
                p = x.split()
                it, ip, cp, ie = int(p[3]), int(p[4]), int(p[5]), int(p[6])
                if it and 2 * ip > ie:            # instructions an iteration are the same on both kinds of core
                    runs[p[1]].append(cp / (it * ip / (ip + ie)))
    c = {k: min(v) for k, v in runs.items()}
    mean = lambda *k: statistics.mean(c[x] for x in k)  # noqa: E731
    return {
        "version": VERSION, "chip": chip()["name"], "raw": {k: round(v, 3) for k, v in c.items()},
        "lat": {"int": c["lat_add"] / 8, "mul": c["lat_mul"] / 8, "fadd": c["lat_fadd"] / 8, "fmul": c["lat_fmul"] / 8, "fma": c["lat_fmadd"] / 8,
                "vint": c["lat_vadd"] / 8, "fdiv64": c["lat_fdiv"] / 8, "fdiv32": c["lat_fdivs"] / 8, "fsqrt": c["lat_fsqrt"] / 8, "sdiv": c["lat_sdiv"] / 8,
                "load": c["near_lines"] - 1, "forward": c["lat_forward"] / 8 - 1, "forward_low": max(0.0, min(c["lat_forward_one"], c["lat_forward"] / 8) - 1)},
        "ports": {"int": 8 / c["thr_add"], "fp": 8 / c["thr_vfadd"], "load": 8 / c["thr_load"], "store": 8 / c["thr_store"], "moves": 12 / c["thr_both"], "width": 34 / c["thr_nop"],
                  "fdiv": 8 / c["thr_vfdiv"], "sdiv": 8 / c["thr_sdiv"]},
        "mispredict": (c["br_random"] - c["br_steady"]) / 0.5,
        "l2": (c["chase_1M"] - c["near_lines"]) / 0.875, "l2_far": c["chase_8M"] - c["near_lines"], "memory": c["chase_64M"] - c["near_lines"],
        "tlb": c["near_pages"] - c["near_lines"], "walk": max(0, c["pages_8000"] - c["chase_2M"]),
        "atomic": c["atomic_apart"], "atomic_next": c["thr_atomic"] / 4, "atomic_shared": mean("atomic_together", "atomic_same"), "lock": c["lock_alone"],
        "line_read": {"l1": c["read_64K"], "l2": c["read_4M"], "memory": c["read_128M"], "memory4": c["read4_32M"]},
        "line_write": {"l1": c["write_64K"], "l2": c["write_4M"], "memory": c["write_128M"], "memory4": c["write4_32M"]},
    }


# How far a price moved between calibrations of one chip, as a part of it. The second level of page addresses is always as far away; a walk
# through the page tables behind it depends on what else is using the caches.
SPREAD = {"branch": 0.05, "tlb": 0.05, "walk": 0.35, "l1_miss": 0.15, "memory": 0.15, "sharing": 0.3, "sync": 0.3}


@lru_cache(1)
def costs() -> dict:
    """This chip's costs: kept from an earlier calibration, shipped with the tool for a chip it was calibrated on, or measured now."""
    slug = re.sub(r"\W+", "_", chip()["name"].lower())
    for f in (collect.CACHE.parent / f"costs-{slug}.json", HERE / f"costs/{slug}.json"):
        if f.exists():
            got = json.loads(f.read_text())
            if got.get("version") == VERSION:
                return got
    got = measure()
    collect.CACHE.parent.mkdir(parents=True, exist_ok=True)
    (collect.CACHE.parent / f"costs-{slug}.json").write_text(json.dumps(got, indent=1))
    return got


if __name__ == "__main__":
    print(json.dumps(measure(), indent=1))
