"""Writes the planted timelines, each with one known main cause, in the two text formats. Run: python3 perf/backends/trace/planted/make.py

They are made up, not recorded: they test the reading and the reasoning, not a machine. The held-out ones have shapes the others don't.
"""
import json
import random
from pathlib import Path


def lanes(units, stages, wait=None, start=lambda u: 0.0):
    """unit -> [(stage, start, ready, end)] in microseconds. After stages in `wait` every unit waits for the slowest; the wait opens the next stage."""
    now, out = {u: start(u) for u in range(units)}, {u: [] for u in range(units)}
    held = {}
    for name, takes in stages:
        for u in range(units):
            ready = held.get(u, now[u])
            out[u].append((name, now[u], ready, ready + takes(u)))
            now[u] = ready + takes(u)
        held = {u: max(now.values()) for u in now} if wait and name in wait else {}
    return out


def helion(got):
    names = list(dict.fromkeys(t[0] for ts in got.values() for t in ts))
    ends = {u: ts[-1][3] for u, ts in got.items()}
    rows = ["helion megakernel timeline", f"kernel k  rank 0  workers {len(got)}  dispatch static", "launches 1 kept of 1  globaltimer step 32 ns",
            "times in us from each launch's first worker entry; stamping adds work, so compare times within this timeline", "",
            f"summary: span median {max(ends.values()):.2f} (min {max(ends.values()):.2f}, max {max(ends.values()):.2f})",
            "  root  tasks  start  end  (medians over launches)  idle med/max  wait med/max  work med/max  name"]
    rows += [f"  {i:<4}  {len(got):<5}  -  -  -  -  -  {n}" for i, n in enumerate(names)] + ["", "launch 1 1000000000000"]
    rows += [f"worker {u} {u} {ts[0][1]:.3f} {ends[u]:.3f}" for u, ts in got.items()]
    rows += [f"task {names.index(n)} {u} {u} {a:.3f} {r:.3f} {b:.3f}" for u, ts in got.items() for n, a, r, b in ts]
    return "\n".join(rows) + "\n"


def chrome(got):
    ev = [{"ph": "M", "name": "thread_name", "pid": 0, "tid": u, "args": {"name": f"core {u}"}} for u in got]
    for u, ts in got.items():
        for n, a, r, b in ts:
            if r > a:
                ev.append({"ph": "X", "name": "wait", "pid": 0, "tid": u, "ts": round(a, 3), "dur": round(r - a, 3)})
            ev.append({"ph": "X", "name": n, "pid": 0, "tid": u, "ts": round(r, 3), "dur": round(b - r, 3)})
    return json.dumps({"traceEvents": ev}, indent=0) + "\n"


def files():
    rnd = random.Random(7)
    jitter = [rnd.random() for _ in range(64)]

    def flat(t):
        return lambda u: t * (1 + 0.02 * jitter[u])

    def one(which, t, slow):
        return lambda u: slow if u == which else t * (1 + 0.02 * jitter[u])
    return {
        # used while writing the tool
        "even.txt": helion(lanes(8, [("load", flat(5)), ("mix", flat(9)), ("store", flat(4))])),
        "gate.txt": helion(lanes(8, [("load", one(2, 3, 30)), ("mix", flat(4))], ["load"])),
        "gate_fixed.txt": helion(lanes(8, [("load", flat(6.4)), ("mix", flat(4))], ["load"])),
        "tail.json": chrome(lanes(6, [("load", flat(3)), ("mix", one(4, 4, 40))])),
        "tail_fixed.json": chrome(lanes(6, [("load", flat(3)), ("mix", flat(10))])),
        "ramp.json": chrome(lanes(6, [("mix", flat(5))], start=lambda u: 6.0 * u)),
        "ramp_fixed.json": chrome(lanes(6, [("mix", flat(5))], start=lambda u: 0.3 * u)),
        # held out
        "level.json": chrome(lanes(12, [(f"layer {i}", flat(3 + i % 2)) for i in range(10)])),
        "layers.txt": helion(lanes(16, [(f"layer {i}", one(i, 1, 9)) for i in range(12)], [f"layer {i}" for i in range(12)])),
        "layers_fixed.txt": helion(lanes(16, [(f"layer {i}", flat(1.5)) for i in range(12)], [f"layer {i}" for i in range(12)])),
        "hub.json": chrome(lanes(10, [("read", flat(2)), ("reduce", one(0, 0.5, 14)), ("write", flat(3))], ["read", "reduce"])),
        "hub_fixed.json": chrome(lanes(10, [("read", flat(2)), ("reduce", flat(1.85)), ("write", flat(3))], ["read", "reduce"])),
        "heavy.txt": helion(lanes(20, [("qkv", flat(2)), ("mlp", lambda u: 60 if u > 17 else 5), ("head", flat(1))])),
        "heavy_fixed.txt": helion(lanes(20, [("qkv", flat(2)), ("mlp", flat(10.5)), ("head", flat(1))])),
        "stairs.json": chrome(lanes(9, [("solve", lambda u: 2 + u * u)])),
        "stairs_fixed.json": chrome(lanes(9, [("solve", flat(24.7))])),
        "late.txt": helion(lanes(10, [("solve", flat(4))], start=lambda u: 0.0 if u == 0 else 25.0)),
        "late_fixed.txt": helion(lanes(10, [("solve", flat(4))])),
    }


if __name__ == "__main__":
    for name, text in files().items():
        (Path(__file__).resolve().parent / name).write_text(text, encoding="utf-8")
