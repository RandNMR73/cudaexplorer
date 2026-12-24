"""The cache model against this Mac: planted loops run for real, beside what the model says they should take.

    python3 cache/compare.py [NAME ...] [--json]

In all but the last two each load needs the one before, so the time should be what the levels' latencies add up to: misses times latency, and nothing overlaps.
`read in order` and the threads are there to show where that sum stops being an answer.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "cpu"))
import caches  # noqa: E402
import core  # noqa: E402

# A ring through `LINES` places, `STEP` lines apart, in random order; then n loads round it. The ring is built first, by the same call, and is a small part of it.
RING = """#include <stddef.h>
#include <stdint.h>
//@ n = {loads}
//@ x = {words}
//@ o = {lines}
void kernel(size_t n, uint64_t *x, uint32_t *o) {{
  uint64_t r = 88172645463325252ull;
  for (uint32_t i = 0; i < {lines}; i++) o[i] = i;
  for (uint32_t i = {lines} - 1; i > 0; i--) {{ r ^= r << 13; r ^= r >> 7; r ^= r << 17; uint32_t j = r % i, t = o[i]; o[i] = o[j]; o[j] = t; }}
  for (uint32_t i = 0; i < {lines}; i++) x[(uint64_t)i * {step} * 16] = (uint64_t)o[i] * {step} * 16;
  uint64_t at = 0;
  for (size_t i = 0; i < n; i++) at = x[at];
  o[0] = (uint32_t)at;
}}
"""
THREADS = """#include <pthread.h>
#include <stddef.h>
#include <stdint.h>
//@ n = 200000
//@ y = 64
typedef struct {{ uint64_t *at; size_t n; }} Job;
static void *work(void *v) {{ Job *j = v; for (size_t i = 0; i < j->n; i++) ++*(volatile uint64_t *)j->at; return 0; }}
void kernel(size_t n, uint64_t *y) {{
  pthread_t t[2]; Job job[2];
  for (int i = 0; i < 2; i++) {{ job[i].at = y + i * {gap}; job[i].n = n; pthread_create(&t[i], 0, work, &job[i]); }}
  for (int i = 0; i < 2; i++) pthread_join(t[i], 0);
}}
"""
ORDER = """#include <stddef.h>
#include <stdint.h>
//@ n = 4194304
void kernel(size_t n, const uint64_t *x, uint64_t *out) { uint64_t s = 0; for (size_t i = 0; i < n; i++) s += x[i]; out[0] = s; }
//@ out = 1
"""


def ring(lines, trips, step=1):
    return RING.format(lines=lines, step=step, loads=lines * trips, words=lines * step * 16)


CASES = [
    ("fits L1", "900 lines, 112 KB", ring(900, 300)),
    ("exactly L1", "1,024 lines, 128 KB", ring(1024, 300)),
    ("just over L1", "1,152 lines, 144 KB: nine for each set of eight", ring(1152, 300)),
    ("a little over L1", "1,056 lines: nine for 32 of the 128 sets", ring(1056, 300)),
    ("twice L1", "2,048 lines, 256 KB", ring(2048, 200)),
    ("same set", "12 lines 16 KB apart: 1.5 KB, all for one set", ring(12, 20000, 128)),
    ("fits L2", "32,768 lines, 4 MB", ring(32768, 20)),
    ("over L2", "196,608 lines, 24 MB", ring(196608, 5)),
    ("read in order", "32 MB from first to last, nothing waits", ORDER),
    ("false sharing", "two threads, counters 8 bytes apart", THREADS.format(gap=1)),
    ("not shared", "two threads, counters 256 bytes apart", THREADS.format(gap=32)),
]


def one(name, about, source, tries=3):
    got = caches.look(source=source, most=4_000_000, warm=True)    # the run is repeated too, so its caches are full
    runs = [core.run(source, "arm-native", compiler="clang") for _ in range(tries)]
    run = min((r for r in runs if r["pcore"]), key=lambda r: r["cycles"], default=None)
    each = got["accesses"]
    first = got["levels"][0]
    out = {"name": name, "about": about, "accesses": got["of"], "simulated": each, "missed": round(first["misses"] / first["accesses"], 4), "reasons": first["reasons"], "modelled": got["wait"] and round(got["wait"]["cycles"] / each, 2),
           "levels": {x["id"]: x["accesses"] for x in got["levels"]}, "measured": run and round(run["cycles"] / got["of"], 2), "measured_ns": run and round(run["wall_ns"] / got["of"], 2), "spread": run and round(run["spread"], 4)}
    out["ratio"] = round(out["measured"] / out["modelled"], 2) if run and out["modelled"] else None
    return out


def main(args):
    names = [a for a in args if not a.startswith("--")]
    rows = []
    for name, about, source in CASES:
        if names and name not in names:
            continue
        r = one(name, about, source)
        rows.append(r)
        if "--json" not in args:
            print(f"{name:<18}{about:<52}{r['missed'] * 100:>6.1f}% missed   modelled {r['modelled'] or 0:>7.2f}   measured {r['measured'] or 0:>7.2f} cycles an access   {r['ratio']}", flush=True)
    if "--json" in args:
        print(json.dumps(rows, indent=1))


if __name__ == "__main__":
    main(sys.argv[1:])
