"""Evidence that doesn't take the software's word: time how long cores need to reach each other, and where loads get slower.

timing.c does the measuring. macOS lets no program choose a core, so this waits for chance to put two threads on every pair.
"""
from __future__ import annotations

import collections
import hashlib
import json
import os
import statistics
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
HOME = Path(os.environ.get("KERNEL_EXPLORER_HOME", Path.home() / ".cache/kernel-explorer"))
SAVED = HOME / "forensics-timing.json"


def build():
    code = (HERE / "timing.c").read_bytes()
    made = HOME / f"forensics-timing-{hashlib.sha256(code).hexdigest()[:12]}"
    if not made.exists():
        HOME.mkdir(parents=True, exist_ok=True)
        got = subprocess.run(["/usr/bin/clang", "-O2", "-o", str(made) + ".new", str(HERE / "timing.c")], capture_output=True, text=True)
        if got.returncode:
            raise SystemExit(f"timing.c didn't build:\n{got.stderr}")
        os.replace(str(made) + ".new", made)
    return made


def clusters(lines):
    """Cores by how fast they reach each other: the round trips of every pair, cut at the widest gap between them."""
    seen = collections.defaultdict(list)
    for line in lines:
        a, b, ns = line.split()
        seen[int(a), int(b)].append(float(ns))
    pairs = {k: statistics.median(v) for k, v in seen.items() if len(v) >= 5}
    cores = sorted({x for k in pairs for x in k})
    want = len(cores) * (len(cores) - 1) // 2
    out = {"pairs": [[a, b, round(ns, 1), round(min(seen[a, b]), 1), len(seen[a, b])] for (a, b), ns in sorted(pairs.items())], "cores": cores, "pairs_wanted": want, "groups": None}
    if len(pairs) < 3:
        return {**out, "why": "Too few pairs of cores were seen to say anything."}
    times = sorted(pairs.values())
    ratio, at = max((b / a, i) for i, (a, b) in enumerate(zip(times, times[1:])))
    if ratio < 1.25:
        return {**out, "why": f"Every pair takes about as long ({times[0]:.0f} to {times[-1]:.0f} ns), so timing shows no clusters."}
    cut = (times[at] * times[at + 1]) ** 0.5
    group = {c: {c} for c in cores}
    for (a, b), ns in pairs.items():
        if ns < cut and group[a] is not group[b]:
            both = group[a] | group[b]
            for c in both:
                group[c] = both
    groups = sorted({tuple(sorted(g)) for g in group.values()})
    inside = [ns for (a, b), ns in pairs.items() if group[a] is group[b]]
    across = [ns for (a, b), ns in pairs.items() if group[a] is not group[b]]
    if not across or max(inside) > min(across):
        return {**out, "why": "The pairs don't fall into clean groups: some inside a group are slower than some across. The computer may have been busy."}
    return {**out, "groups": [list(g) for g in groups], "inside": statistics.median(inside), "across": statistics.median(across), "gap": round(ratio, 2),
            "why": f"{len(pairs)} of {want} pairs seen; the slowest inside a group took {max(inside):.0f} ns and the fastest across {min(across):.0f} ns."}


def steps(lines):
    """Where a load gets slower: rises of at least half again, each from the last flat size to the first flat one after it.

    Another program can only make a size look slower than it is, so each size counts as no slower than any larger one.
    """
    pts = [(int(a), float(b)) for a, b in (x.split() for x in lines)]
    low = [min(ns for _, ns in pts[i:]) for i in range(len(pts))]
    out, i = [], 1
    while i < len(pts):
        if low[i] < low[i - 1] * 1.2:
            i += 1
            continue
        start = end = i
        while i < len(pts) and (low[i] >= low[i - 1] * 1.08 or i + 1 < len(pts) and low[i + 1] >= low[i] * 1.08):
            end, i = i if low[i] >= low[i - 1] * 1.08 else end, i + 1
        if low[end] >= low[start - 1] * 1.5:
            out.append({"bytes": pts[start - 1][0], "until": pts[end][0], "from_ns": round(low[start - 1], 2), "to_ns": round(low[end], 2)})
        i = max(i, end + 1)
    return {"points": pts, "steps": out}


def measure(seconds=12, say=lambda x: print(x, file=sys.stderr)):
    if sys.platform != "darwin":
        raise SystemExit("Timing is only written for macOS so far.")
    tool = build()

    def run(*args):
        got = subprocess.run([str(tool), *map(str, args)], capture_output=True, text=True, timeout=240)
        if got.returncode:
            raise SystemExit(f"timing {' '.join(map(str, args))} failed: {got.stderr or got.returncode}")
        return got.stdout.splitlines()
    say(f"Passing a cache line between cores for {seconds} seconds")
    got = {"format": "chip-timing/1", "when": time.strftime("%Y-%m-%d"), "load_before": round(os.getloadavg()[0], 1), "clusters": clusters(run("pairs", seconds)), "sizes": {}}
    for who in ("fast", "slow"):
        say(f"Loads from 16 KB up on the {'performance' if who == 'fast' else 'efficiency'} cores")
        got["sizes"][who] = steps(run("sizes", who))
    HOME.mkdir(parents=True, exist_ok=True)
    SAVED.write_text(json.dumps(got))
    return got


def saved():
    """The last timing taken on this computer, or None."""
    try:
        return json.loads(SAVED.read_text())
    except (OSError, ValueError):
        return None
