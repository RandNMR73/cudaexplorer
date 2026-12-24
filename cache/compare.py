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

# A ring through `lines` places, `gap` words apart, in random order; then n loads round it, each needing the one before. The first call builds the ring, and what is
# timed and counted comes after it: a ring built in every call was a quarter of the accesses of "fits L2" and half of "over L2".
RING = """#include <stddef.h>
#include <stdint.h>
//@ n = {loads}
//@ out = 1
static uint64_t x[{words}] __attribute__((aligned(16384)));
static uint32_t o[{lines}];
static int built;
void kernel(size_t n, uint64_t *out) {{
  if (!built) {{
    uint64_t r = 88172645463325252ull;
    for (uint32_t i = 0; i < {lines}; i++) o[i] = i;
    for (uint32_t i = {lines} - 1; i > 0; i--) {{ r ^= r << 13; r ^= r >> 7; r ^= r << 17; uint32_t j = r % i, t = o[i]; o[i] = o[j]; o[j] = t; }}
    for (uint32_t i = 0; i < {lines}; i++) x[(uint64_t)i * {gap}] = (uint64_t)o[i] * {gap};
    built = 1;
  }}
  uint64_t at = 0;
  for (size_t i = 0; i < n; i++) at = x[at];
  out[0] = at;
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


def ring(lines, trips, gap=16):
    return RING.format(lines=lines, gap=gap, loads=lines * trips, words=lines * gap)


CASES = [
    ("fits L1", "900 lines, 112 KB", ring(900, 300)),
    ("exactly L1", "1,024 lines, 128 KB", ring(1024, 300)),
    ("just over L1", "1,152 lines, 144 KB: nine for each set of eight", ring(1152, 300)),
    ("a little over L1", "1,056 lines: nine for 32 of the 128 sets", ring(1056, 300)),
    ("twice L1", "2,048 lines, 256 KB", ring(2048, 200)),
    ("same set", "12 lines 16 KB apart: 1.5 KB, all for one set", ring(12, 20000, 2048)),
    ("fits L2", "32,768 lines, 4 MB", ring(32768, 40)),
    ("over L2", "196,608 lines, 24 MB", ring(196608, 6)),
    ("read in order", "32 MB from first to last, nothing waits", ORDER),
    ("false sharing", "two threads, counters 8 bytes apart", THREADS.format(gap=1)),
    ("not shared", "two threads, counters 256 bytes apart", THREADS.format(gap=32)),
]


# Three loops nobody had timed. What the range should be was written down, and committed, before the first run.
UNSEEN = [
    ("eleven for eight", "1,408 lines, 176 KB: eleven for each set of eight", ring(1408, 300)),
    ("no order at all", "24,576 words in 1,536 lines, 192 KB: any line may come next", ring(24576, 20, 1)),
    ("more pages than fit", "24,576 lines, 3 MB: 192 pages for a first TLB of 160", ring(24576, 30)),
]


# Cycles an access, from the strict rule to the random one, with 6 cycles for each page the first TLB lacks. Written on 2026-12-23 before the loops had run once.
# Inside means between the two, give or take 1%: that is how well the model does where the rule plays no part. The third has almost no range, because the rule makes no
# difference to it. "fits L2" came out above its figure, so this one may too.
PREDICTED = {"eleven for eight": (10.82, 17.50), "no order at all": (8.74, 8.87), "more pages than fit": (18.52, 18.53)}


def modelled(source):
    """Cycles an access, lowest and highest of the two rules, and the share of accesses the first level lacked, the same way."""
    got = caches.look(source=source, most=4_000_000, warm=True)    # the timed calls are repeated too, so their caches are full
    n, l1, wait = got["accesses"], got["levels"][0], got["wait"]
    other = l1.get("random", l1)
    return {"accesses": got["of"], "simulated": n, "modelled": sorted(round(v / n, 2) for v in (wait["cycles"], wait.get("random", wait["cycles"]))),
            "missed": sorted(round(x["misses"] / x["accesses"], 4) for x in (l1, other))}


def timed(source, accesses, tries=5):
    """The quickest of the runs that stayed on a performance core."""
    run = min((r for r in (core.run(source, "arm-native", compiler="clang") for _ in range(tries)) if r["pcore"]), key=lambda r: r["cycles"], default=None)
    return run and {"measured": round(run["cycles"] / accesses, 2), "measured_ns": round(run["wall_ns"] / accesses, 2), "spread": round(run["spread"], 4)}


def one(name, about, source):
    out = {"name": name, "about": about, **modelled(source)}
    out.update(timed(source, out["accesses"]) or {"measured": None})
    lo, hi = PREDICTED.get(name, out["modelled"])
    out["inside"] = out["measured"] and lo * .99 <= out["measured"] <= hi * 1.01
    return out


def main(args):
    names = [a for a in args if not a.startswith("--")]
    rows = []
    for name, about, source in CASES + UNSEEN:
        if names and name not in names:
            continue
        r = one(name, about, source)
        rows.append(r)
        if "--json" not in args:
            ends = lambda v, f: f(v[0]) if v[1] - v[0] <= .01 * v[1] else f"{f(v[0])} to {f(v[1])}"  # noqa: E731
            print(f"{name:<19}{about:<62}{ends(r['missed'], lambda v: f'{v * 100:.1f}'):>14}% missed   modelled {ends(r['modelled'], lambda v: f'{v:.2f}'):>14}   measured {r['measured'] or 0:>7.2f} cycles an access   {'inside' if r['inside'] else 'outside'}", flush=True)
    if "--json" in args:
        print(json.dumps(rows, indent=1))


if __name__ == "__main__":
    main(sys.argv[1:])
