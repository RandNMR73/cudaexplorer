"""How much 1 to 4 cores of one kind move at once on this Mac: from L1, from the L2 they share, and from memory.

    python3 chips/bandwidth.py [--seconds 50]       ask what has fewest answers, for so long; every answer is kept
    python3 chips/bandwidth.py show                 what came out, and the spread

Samples go to chips/samples/ID-bandwidth.jsonl, and measure_mac.py makes the facts from them. A sample is thrown away when a thread strayed to the other kind of core.
"""
from __future__ import annotations

import json
import os
import statistics
import subprocess
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
WHAT = ("read", "write", "copy")
SIZES = {"P": {"l1": 64 << 10, "l2": 2 << 20, "memory": 64 << 20}, "E": {"l1": 32 << 10, "l2": 512 << 10, "memory": 64 << 20}}        # of each thread: four fit into the L2 they share, 16 MB and 4 MB
STRAYED, ENOUGH = .01, 12               # the most of a thread's cycles on the other kind of core; samples of each question


def here():
    out = subprocess.run(["/usr/sbin/sysctl", "-n", "machdep.cpu.brand_string"], capture_output=True, text=True).stdout.strip()
    return out, out.lower().replace(" ", "_")


def kept(id_):
    f = HERE / f"samples/{id_}-bandwidth.jsonl"
    return f, [json.loads(x) for x in f.read_text().splitlines()] if f.exists() else []


def good(s):
    return all(cycles and strayed <= STRAYED * cycles for _, _, cycles, strayed, _, _ in s["each"])


def gbs(s):
    """What all threads moved in a second, by the clock on the wall."""
    return sum(moved / ns for moved, ns, *_ in s["each"])


def cycle(s):
    """Bytes in one cycle of a core, over the cores. Time in which another program had the core isn't in it."""
    return statistics.mean(moved / cycles for moved, _, cycles, *_ in s["each"])


def answers(samples):
    """{(core, where, what, threads): {"gbs", "middle", "low", "cycle", "n", "when", "busy"}}: the best sample, and the middle one."""
    of = {}
    for s in samples:
        where = next((k for k, v in SIZES[s["core"]].items() if v == s["bytes"]), None)
        if where and good(s):
            of.setdefault((s["core"], where, s["what"], s["threads"]), []).append(s)
    out = {}
    for k, all_ in of.items():
        v = sorted(map(gbs, all_))
        out[k] = {"gbs": v[-1], "middle": statistics.median(v), "low": v[0], "cycle": max(map(cycle, all_)), "cycles": sorted(map(cycle, all_)), "n": len(v), "when": max(s["when"] for s in all_), "busy": statistics.median(s["busy"] for s in all_)}
    return out


def length(k):
    """Milliseconds of one sample. The more cores, the sooner another program takes one of them and moves a thread to the other kind: 60 ms never went well with four."""
    return 25 if k[1] == "memory" else 8


def ask(seconds):
    _, id_ = here()
    f, samples = kept(id_)
    f.parent.mkdir(exist_ok=True)
    end = time.time() + seconds
    with tempfile.TemporaryDirectory(prefix="bandwidth-") as tmp:
        exe = Path(tmp, "bandwidth")
        subprocess.run(["clang", "-O2", "-o", str(exe), str(HERE / "bandwidth.c")], check=True)
        todo = [(c, w, k, n) for n in (1, 2, 3, 4) for c in SIZES for w in SIZES[c] for k in WHAT]
        while time.time() < end:
            count = {k: 0 for k in todo}
            for k, a in answers(samples).items():
                count[k] = a["n"]
            tried = {k: sum((s["core"], s["what"], s["threads"], s["bytes"], s.get("ms")) == (k[0], k[2], k[3], SIZES[k[0]][k[1]], length(k)) for s in samples) for k in todo}
            left = [k for k in todo if count[k] < ENOUGH and tried[k] < 20 * ENOUGH]
            if not left:
                print("all asked")
                return 0
            c, w, k, n = min(left, key=lambda x: (tried[x], todo.index(x)))
            r = subprocess.run([str(exe), c, k, str(n), str(SIZES[c][w]), str(length((c, w, k, n))), "8"], capture_output=True, text=True, timeout=60)
            more = [{**json.loads(x), "ms": length((c, w, k, n)), "when": time.strftime("%Y-%m-%d"), "busy": round(os.getloadavg()[0], 1)} for x in r.stdout.splitlines()]
            samples += more
            with open(f, "a") as out:
                out.writelines(json.dumps(x) + "\n" for x in more)
    print(f"{len(left)} questions want more samples")
    return 0


def show():
    print(f"{'':<8}{'cores':>6}{'best GB/s':>11}{'middle':>8}{'lowest':>8}{'bytes a cycle':>15}{'samples':>9}")
    for (c, w, k, n), a in sorted(answers(kept(here()[1])[1]).items()):
        print(f"{c} {w:<7}{k:<6}{n:>2}{a['gbs']:>11.1f}{a['middle']:>8.1f}{a['low']:>8.1f}{a['cycle']:>12.1f}{a['n']:>9}   load {a['busy']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(show() if "show" in sys.argv else ask(float(sys.argv[sys.argv.index("--seconds") + 1]) if "--seconds" in sys.argv else 50))
