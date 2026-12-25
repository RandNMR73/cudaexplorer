"""The cache model against this Mac: planted loops run for real, beside what the model says they should take.

    python3 cache/compare.py [NAME ...] [--json]     the loops that shaped the model: modelled and timed in one go. --model: only modelled, which a busy Mac doesn't disturb
    python3 cache/compare.py predict [NAME ...]      the ranges of the loops kept for testing, into cache/predictions.json. One that stands there is never changed
    python3 cache/compare.py time NAME ...           times loops that have a prediction, half a minute each, and keeps every call in cache/samples/ID-loops.jsonl
    python3 cache/compare.py report                  predictions beside timings, hits and misses

In all but `read in order` and the threads each load needs the one before, so the time should be what the levels' latencies add up to, and nothing overlaps.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import statistics
import subprocess
import sys
import tempfile
import time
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


# Loops kept for testing the figures of 2026-12-24 or later. The three in UNSEEN have been timed, so they can't be proof again.
CHAIN = """#include <stddef.h>
#include <stdint.h>
//@ n = {loads}
//@ out = 1
static uint64_t x[{words}] __attribute__((aligned(16384)));
static uint32_t o[{items}];
static int built;
static uint64_t r = 88172645463325252ull;
static uint32_t below(uint32_t n) {{ r ^= r << 13; r ^= r >> 7; r ^= r << 17; return r % n; }}
static void mix(uint32_t *p, uint32_t n) {{ for (uint32_t i = n; i > 1; i--) {{ uint32_t j = below(i), t = p[i - 1]; p[i - 1] = p[j]; p[j] = t; }} }}
static void build(void) {{
{build}
}}
void kernel(size_t n, uint64_t *out) {{
  if (!built) {{ build(); built = 1; }}
  uint64_t at = o[0];
  for (size_t i = 0; i < n; i++) at = x[at];
  out[0] = at;
}}
"""
LINK = "  for (uint32_t i = 0; i < {n}; i++) x[o[i]] = o[(i + 1) % {n}];"


def chain(items, words, loads, *build):
    """`build` fills o with the words to visit, in order."""
    return CHAIN.format(items=items, words=words, loads=loads, build="\n".join([*build, LINK.format(n=items)]))


def windows(lines, pages):
    """All lines of `pages` pages in random order, then those of the next, the pages themselves in random order."""
    of, all_ = pages * 128, lines // 128
    return [f"  static uint32_t p[{all_}]; for (uint32_t i = 0; i < {all_}; i++) p[i] = i; mix(p, {all_});",
            f"  for (uint32_t i = 0; i < {lines}; i++) o[i] = (p[i / 128] * 128 + i % 128) * 16;",
            f"  for (uint32_t i = 0; i < {lines}; i += {of}) mix(o + i, {lines} - i < {of} ? {lines} - i : {of});"]


TEST = [
    ("page by page, 320 KB", "2,560 lines, the lines of one page in any order, then the next page", chain(2560, 2560 * 16, 2560 * 150, *windows(2560, 1))),
    ("small and large in turn", "a word of a 32 KB table, then a line of 512 KB, 4,096 of each", chain(
        8192, 4096 + 4096 * 16, 8192 * 60, "  static uint32_t a[4096], b[4096]; for (uint32_t i = 0; i < 4096; i++) a[i] = i, b[i] = 4096 + i * 16;", "  mix(a, 4096); mix(b, 4096);",
        "  for (uint32_t i = 0; i < 4096; i++) o[2 * i] = a[i], o[2 * i + 1] = b[i];")),
    ("each line twice", "6,144 lines, 768 KB in any order, two words of each", chain(
        12288, 6144 * 16, 12288 * 40, "  static uint32_t a[6144]; for (uint32_t i = 0; i < 6144; i++) a[i] = i * 16;", "  mix(a, 6144);", "  for (uint32_t i = 0; i < 6144; i++) o[2 * i] = a[i], o[2 * i + 1] = a[i] + 8;")),
    ("thin over 700 pages", "14,000 lines, 20 on each of 700 pages, in any order", chain(
        14000, 700 * 2048, 14000 * 60, "  for (uint32_t i = 0; i < 14000; i++) o[i] = (i / 20 * 128 + (i % 20 * 6 + i / 20 * 37) % 128) * 16;", "  mix(o, 14000);")),
    ("every fifth line", "24,576 lines, 3 MB, in steps of five lines, five times round", chain(24576, 24576 * 16, 24576 * 30, "  for (uint32_t i = 0; i < 24576; i++) o[i] = i * 5 % 24576 * 16;")),
    ("9 MB in any order", "73,728 lines on 576 pages, over half of L2", chain(73728, 73728 * 16, 73728 * 12, *windows(73728, 576))),
    ("12 MB by eight pages", "98,304 lines, three quarters of L2, eight pages at a time", chain(98304, 98304 * 16, 98304 * 10, *windows(98304, 8))),
    # These two came after "each line twice" had missed and the first cache's line had been measured as 64 bytes: they test that
    ("records of 96 bytes", "5,000 records, 469 KB in any order: the first word of each and the one 64 bytes on", chain(
        10000, 60000, 10000 * 50, "  static uint32_t a[5000]; for (uint32_t i = 0; i < 5000; i++) a[i] = i * 12;", "  mix(a, 5000);", "  for (uint32_t i = 0; i < 5000; i++) o[2 * i] = a[i], o[2 * i + 1] = a[i] + 8;")),
    ("four words of a line", "3,000 pieces of 128 bytes, 375 KB in any order: words 0, 3, 9 and 14", chain(
        12000, 48000, 12000 * 40, "  static uint32_t a[3000]; for (uint32_t i = 0; i < 3000; i++) a[i] = i * 16;", "  mix(a, 3000);",
        "  for (uint32_t i = 0; i < 3000; i++) o[4 * i] = a[i], o[4 * i + 1] = a[i] + 3, o[4 * i + 2] = a[i] + 9, o[4 * i + 3] = a[i] + 14;")),
]
PREDICTIONS = Path(__file__).resolve().parent / "predictions.json"
KEPT = Path(__file__).resolve().parent / "samples" / "apple_m3-loops.jsonl"


def written():
    return json.loads(PREDICTIONS.read_text()) if PREDICTIONS.exists() else {}


def predict(names):
    done = written()
    for name, about, source in TEST:
        if names and name not in names or name in done:
            continue
        got = caches.look(source=source, most=4_000_000, warm=True)
        n, w = got["accesses"], got["wait"]
        per = lambda r: [round(v / n, 2) for v in r]  # noqa: B023,E731
        done[name] = {"about": about, "when": time.strftime("%Y-%m-%d %H:%M"), "source": hashlib.sha256(source.encode()).hexdigest()[:16], "accesses": got["of"], "simulated": n, "range": per(w["range"]), "cases": {c["on"]: per(c["range"]) for c in w["cases"]},
                      "latencies": {x["id"]: [x["latency"], x["to"]] for x in w["parts"]}}
        PREDICTIONS.write_text(json.dumps(done, indent=1) + "\n")
        print(name, done[name]["range"], done[name]["cases"], flush=True)


def time_(names, seconds=25, each=40):
    done = written()
    for name, _, source in TEST:
        if name not in names:
            continue
        if name not in done or done[name]["source"] != hashlib.sha256(source.encode()).hexdigest()[:16]:
            raise SystemExit(f"{name}: write its prediction down first (python3 cache/compare.py predict).")
        with tempfile.TemporaryDirectory() as tmp:
            Path(tmp, "kernel.c").write_text(source)
            subprocess.run(["clang", "-mcpu=native", "-O3", "-o", f"{tmp}/loop", f"{tmp}/kernel.c", str(Path(__file__).resolve().parent / "loop.c")], check=True)
            n = int(next(x for x in source.splitlines() if x.startswith("//@ n")).split("=")[1])
            load = round(os.getloadavg()[0], 1)
            out = subprocess.run([f"{tmp}/loop", str(n), str(seconds), str(each)], capture_output=True, text=True, timeout=seconds + 30).stdout
        rows = [json.loads(x) for x in out.splitlines()]
        with KEPT.open("a") as f:
            for r in rows:
                f.write(json.dumps({"loop": name, "when": time.strftime("%Y-%m-%d %H:%M"), "load": load, "accesses": n, **r}) + "\n")
        print(f"{name}: {len(rows)} calls", flush=True)


def report():
    """Every prediction: the middle call of each group of cores against that group's range, give or take 1%."""
    done, rows = written(), [json.loads(x) for x in KEPT.read_text().splitlines()] if KEPT.exists() else []
    hits = tests = 0
    for name, p in done.items():
        mine = [r for r in rows if r["loop"] == name]
        for on, (lo, hi) in (p["cases"] or {"any core": p["range"]}).items():
            cores = {int(x) for x in re.findall(r"\d+", on)}
            v = sorted(r["cycles"] / r["accesses"] for r in mine if not cores or r["on_core"] in cores)
            if not v:
                print(f"{name:<25}{on:<16}{lo:>7.2f} to {hi:<7.2f} not timed")
                continue
            at = statistics.median(v)
            ok = lo * .99 <= at <= hi * 1.01
            hits, tests = hits + ok, tests + 1
            print(f"{name:<25}{on:<16}{lo:>7.2f} to {hi:<7.2f} middle {at:>7.2f}  (10% to 90%: {v[len(v) // 10]:.2f} to {v[len(v) * 9 // 10]:.2f}, {len(v)} calls)  {'inside' if ok else f'{(at / hi - 1) * 100:.0f}% above' if at > hi else f'{(1 - at / lo) * 100:.0f}% below'}")
    print(f"{hits} of {tests} inside")


def modelled(source):
    """Cycles an access, lowest and highest of the two rules, and the share of accesses the first level lacked, the same way."""
    got = caches.look(source=source, most=4_000_000, warm=True)    # the timed calls are repeated too, so their caches are full
    n, l1, wait = got["accesses"], got["levels"][0], got["wait"]
    other = l1.get("random", l1)
    return {"accesses": got["of"], "simulated": n, "modelled": [round(v / n, 2) for v in wait["range"]],
            "missed": sorted(round(x["misses"] / x["accesses"], 4) for x in (l1, other))}


def timed(source, accesses, tries=5):
    """The quickest of the runs that stayed on a performance core."""
    run = min((r for r in (core.run(source, "arm-native", compiler="clang") for _ in range(tries)) if r["pcore"]), key=lambda r: r["cycles"], default=None)
    return run and {"measured": round(run["cycles"] / accesses, 2), "measured_ns": round(run["wall_ns"] / accesses, 2), "spread": round(run["spread"], 4)}


def one(name, about, source, clock=True):
    out = {"name": name, "about": about, **modelled(source)}
    out.update(clock and timed(source, out["accesses"]) or {"measured": None})
    lo, hi = PREDICTED.get(name, out["modelled"])
    out["inside"] = out["measured"] and lo * .99 <= out["measured"] <= hi * 1.01
    return out


def main(args):
    if args[:1] in (["predict"], ["time"], ["report"]):
        return {"predict": predict, "time": time_, "report": lambda _: report()}[args[0]](args[1:])
    names = [a for a in args if not a.startswith("--")]
    rows = []
    for name, about, source in CASES + UNSEEN:
        if names and name not in names:
            continue
        r = one(name, about, source, "--model" not in args)
        rows.append(r)
        if "--json" not in args:
            ends = lambda v, f: f(v[0]) if v[1] - v[0] <= .01 * v[1] else f"{f(v[0])} to {f(v[1])}"  # noqa: E731
            print(f"{name:<19}{about:<62}{ends(r['missed'], lambda v: f'{v * 100:.1f}'):>14}% missed   modelled {ends(r['modelled'], lambda v: f'{v:.2f}'):>14}   measured {r['measured'] or 0:>7.2f} cycles an access   {'inside' if r['inside'] else 'outside' if r['measured'] else 'not timed'}", flush=True)
    if "--json" in args:
        print(json.dumps(rows, indent=1))


if __name__ == "__main__":
    main(sys.argv[1:])
