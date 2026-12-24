"""Measures this Mac's GPU with small kernels whose cost follows from one thing each. What comes out prices the causes in metal_explain.py and fills chips/ID.json.

    python3 perf/backends/metal/metal_facts.py --turn      # measures for about half a minute, saves, and ends with 1 when nothing is left
    python3 perf/backends/metal/metal_facts.py --write     # writes chips/m3-gpu.json from what was saved

Times come from Metal's GPUStartTime and GPUEndTime. Cycles are those times by the mean clock macOS reports for the same moments (private, see metal_run.py).
"""
from __future__ import annotations

import datetime
import json
import os
import statistics
import struct
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))
import metal_run as R  # noqa: E402

HEAD = "#include <metal_stdlib>\nusing namespace metal;\nstruct K { float b, c, e; uint n, m, d, z; };\n"
KB, MB = 1024, 1 << 20
CHIP = {"Apple M3": "m3-gpu"}

# (the kind of work, its type, the first value, one step on v, how many operations of the kind a step has, other kinds in it)
OPS = [
    ("float", "float", "float(i) * 1e-7f + b", "v = fma(v, b, c);", 1, {}),
    ("half", "half", "half(i & 1023) * 1e-4h + half(b)", "v = fma(v, half(b), half(c));", 1, {}),
    ("int", "uint", "i + n", "v = (v + n) ^ m;", 2, {}),
    ("mul", "uint", "i + n", "v = v * n + m;", 1, {"int": 1}),
    ("idiv", "uint", "i + n", "v = v / d + m;", 1, {"int": 1}),
    ("fdiv", "float", "float(i) * 1e-7f + b", "v = c / v + b;", 1, {"float": 1}),
    ("sqrt", "float", "float(i) * 1e-7f + b", "v = sqrt(v) + c;", 1, {"float": 1}),
    ("rsqrt", "float", "float(i) * 1e-7f + b", "v = rsqrt(v) + c;", 1, {"float": 1}),
    ("sin", "float", "float(i) * 1e-7f + b", "v = sin(v) + c;", 1, {"float": 1}),
    ("exp", "float", "float(i) * 1e-7f + b", "v = exp(v * b) - c;", 1, {"float": 2}),
    ("exp2", "float", "float(i) * 1e-7f + b", "v = exp2(v * b) - c;", 1, {"float": 2}),
    ("log2", "float", "float(i) * 1e-7f + b", "v = log2(v) + c * 9.0f;", 1, {"float": 1}),
    ("convert", "float", "float(i) * 1e-7f + b", "v = float(uint(v) ^ n);", 2, {"int": 1}),
]
STEPS, TURNS = 16, 32
CONST = struct.pack("<fffIIII", 0.7, 0.3, 1.1, 0x9E3779B1, 0x55555555, 7, 0)


def op_kernel(name, kind, first, step):
    return f"""kernel void op_{name}(device uint *out [[buffer(0)]], constant K &k [[buffer(1)]], uint i [[thread_position_in_grid]]) {{
    const float b = k.b, c = k.c; const uint n = k.n, m = k.m, d = k.d; (void)b; (void)c; (void)n; (void)m; (void)d;
    {kind} v = {first};
    for (uint t = 0; t < {TURNS}; t++) {{ {' '.join([step] * STEPS)} }}
    if (v == {kind}(k.z + 12345)) out[i & 1023] = 1;
}}
"""


MEMORY = """
kernel void empty(uint i [[thread_position_in_grid]]) {}
kernel void chase(device const uint *ring [[buffer(0)]], device uint *out [[buffer(1)]], constant uint2 &k [[buffer(2)]], uint i [[thread_position_in_grid]]) {
    uint at = k.y;
    for (uint t = 0; t < k.x; t++) at = ring[at / 4];
    out[i] = at;
}
kernel void group_chase(device uint *out [[buffer(1)]], constant uint2 &k [[buffer(2)]], threadgroup uint *ring [[threadgroup(0)]], uint i [[thread_position_in_grid]], uint l [[thread_index_in_threadgroup]]) {
    if (l == 0) for (uint j = 0; j < 1024; j++) ring[j] = (j * 5 + 1) & 1023;
    threadgroup_barrier(mem_flags::mem_threadgroup);
    uint at = k.y;
    for (uint t = 0; t < k.x; t++) at = ring[at];
    out[i] = at;
}
// every lane reads 4 floats a turn; each SIMD group walks lines of its own through a window of k.y bytes
kernel void read_window(device const float4 *a [[buffer(0)]], device float4 *out [[buffer(1)]], constant uint2 &k [[buffer(2)]], uint i [[thread_position_in_grid]]) {
    uint mask = k.y / 16 - 1, at = i * 37; float4 s = 0;
    at = i;
    for (uint t = 0; t < k.x; t++) { s += a[at & mask]; at += 1u << 15; at ^= t * 32; }
    if (s.x == 12345.0f) out[i & 1023] = s;
}
kernel void write_window(device float4 *a [[buffer(0)]], constant uint2 &k [[buffer(2)]], uint i [[thread_position_in_grid]]) {
    uint mask = k.y / 16 - 1, at = i;
    for (uint t = 0; t < k.x; t++) { a[at & mask] = float4(t); at += 1u << 15; at ^= t * 32; }
}
kernel void group_read(device float4 *out [[buffer(1)]], constant uint2 &k [[buffer(2)]], threadgroup float4 *a [[threadgroup(0)]], uint i [[thread_position_in_grid]]) {
    uint at = i; float4 s = 0;
    for (uint t = 0; t < k.x; t++) { s += a[at & 1023]; at += 32; }
    if (s.x == 12345.0f) out[i & 1023] = s;
}
kernel void add_one(device atomic_uint *a [[buffer(0)]], constant uint2 &k [[buffer(2)]], uint i [[thread_position_in_grid]]) {
    for (uint t = 0; t < k.x; t++) atomic_fetch_add_explicit(&a[(i * k.y) & 0xfffff], 1, memory_order_relaxed);
}
kernel void barriers(device uint *out [[buffer(1)]], constant uint2 &k [[buffer(2)]], uint i [[thread_position_in_grid]]) {
    uint v = i;
    for (uint t = 0; t < k.x; t++) { v += k.y; threadgroup_barrier(mem_flags::mem_threadgroup); }
    if (v == 12345) out[0] = v;
}
kernel void sums(device float *out [[buffer(1)]], constant uint2 &k [[buffer(2)]], uint i [[thread_position_in_grid]]) {
    float v = i;
    for (uint t = 0; t < k.x; t++) v = simd_sum(v) * 0.03f;
    if (v == 12345.0f) out[0] = v;
}
"""
SIZES = [4 * KB, 8 * KB, 16 * KB, 32 * KB, 64 * KB, 128 * KB, 256 * KB, 512 * KB, MB, 2 * MB, 4 * MB, 8 * MB, 16 * MB, 32 * MB, 64 * MB, 128 * MB, 256 * MB]


class Bench:
    """Runs one kernel a number of times beside a reference and gives seconds, cycles and how far they spread."""

    def __init__(self, folder):
        text = HEAD + "".join(op_kernel(n, t, a, s) for n, t, a, s, _, _ in OPS) + MEMORY
        src = Path(folder) / "facts.metal"
        src.write_text(text, encoding="utf-8")
        self.lib = R.library(R.air(src), folder, "facts")
        self.host, self.meter, self.pipes = R.Host(), R.Meter(), {}
        self.host.ask("buffer", id="out", bytes=16 * KB)

    def pipe(self, name):
        if name not in self.pipes:
            self.pipes[name] = self.host.ask("pipeline", id=name, library=str(self.lib), function=name)
        return self.pipes[name]

    REF = 1 << 17                               # threads of the reference: `op_float`, 512 multiply-adds each

    def reference(self):
        self.pipe("op_float")
        return {"id": "ref", "pipeline": "op_float", "grid": [self.REF, 1, 1], "group": [1024, 1, 1], "bind": {"0": {"buffer": "out"}, "1": R.raw(CONST)}}

    def time(self, name, threads, bind, group=None, samples=15, copies=1, warm=0.12, memory=0):
        """{"seconds": median, "low", "high", "ref": the reference's median, "ratio": median of time over reference, and its spread}."""
        most = self.pipe(name)["most_threads"]
        run = {"id": "x", "pipeline": name, "grid": [threads, 1, 1], "group": [min(group or most, most), 1, 1], "bind": {"1": {"buffer": "out"}, **bind}, "copies": copies, "groups": {"0": memory} if memory else {}}
        self.host.run([run], samples=1, limit=0.3)
        a = self.meter.read()
        got, stopped = self.host.run([run], samples=samples, limit=0.3, budget=1.5, reference=self.reference(), warm=warm)
        seen, rows = self.meter.between(a, self.meter.read()), got["x"]
        t, q = sorted(s.gpu for s in rows), sorted(s.gpu / s.ref for s in rows)
        cut = len(t) // 10
        return {"seconds": statistics.median(t), "low": t[cut], "high": t[-1 - cut], "samples": len(t), "ref": statistics.median(s.ref for s in rows),
                "ratio": statistics.median(q), "ratio_low": q[cut], "ratio_high": q[-1 - cut], "hz": seen["hz"], "queue": statistics.median(s.queue for s in rows),
                "encode": statistics.median(s.encode + s.commit for s in rows), "notify": statistics.median(s.notify for s in rows), "joules": seen["joules"], "wall": seen["seconds"]}


def two(a, b):
    return R.raw(struct.pack("<II", a, b))


def jobs():
    """[(name, how)]: each measures one thing in about a second, `how(bench)` giving what is kept."""
    out = []
    for name, *_ in OPS:
        out.append((f"op/{name}", lambda b, n=name: b.time(f"op_{n}", 1 << 19 if n not in ("float", "half", "int") else 1 << 20, {"0": {"buffer": "out"}, "1": R.raw(CONST)})))
        out.append((f"latency/{name}", lambda b, n=name: b.time(f"op_{n}", 32, {"0": {"buffer": "out"}, "1": R.raw(CONST)}, group=32, copies=1, samples=41)))
    out.append(("launch/1", lambda b: b.time("empty", 1, {}, samples=101)))
    for n in (1 << 16, 1 << 20, 1 << 22):
        out.append((f"launch/{n}", lambda b, n=n: b.time("empty", n, {}, samples=41)))
    out.append(("launch/small groups", lambda b: b.time("empty", 1 << 20, {}, group=32, samples=41)))
    out.append(("clock", lambda b: b.time("op_float", Bench.REF, {"0": {"buffer": "out"}, "1": R.raw(CONST)}, samples=31, warm=0)))
    for turns in (0, 4096):
        out.append((f"group chase/{turns}", lambda b, t=turns: b.time("group_chase", 1, {"2": two(t, 0)}, group=1, samples=31, memory=4 * KB)))
    for size in SIZES:
        def ring(b, size=size):
            b.host.ask("buffer", id="ring", bytes=size, fill="ring", step=128, seed=size)
            turns = 20000 if size <= MB else 8000
            zero = b.time("chase", 1, {"0": {"buffer": "ring"}, "2": two(0, 0)}, group=1, samples=21)
            got = b.time("chase", 1, {"0": {"buffer": "ring"}, "2": two(turns, 0)}, group=1, samples=11)
            b.host.ask("drop", id="ring")
            return {**got, **{k: (got[k] - zero[k]) / turns for k in ("seconds", "ratio")}, "low": (got["low"] - zero["seconds"]) / turns, "high": (got["high"] - zero["seconds"]) / turns,
                    "ratio_low": (got["ratio_low"] - zero["ratio"]) / turns, "ratio_high": (got["ratio_high"] - zero["ratio"]) / turns}
        out.append((f"chase/{size}", ring))
        for what in ("read", "write"):
            def window(b, size=size, what=what):
                b.host.ask("buffer", id="window", bytes=size, fill="zero")
                turns = 64
                got = b.time(f"{what}_window", 1 << 18, {"0": {"buffer": "window"}, "2": two(turns, size)}, samples=11)
                b.host.ask("drop", id="window")
                return {**got, "bytes": (1 << 18) * turns * 16}
            out.append((f"{what}/{size}", window))
    out.append(("group read", lambda b: b.time("group_read", 1 << 19, {"2": two(128, 0)}, samples=11, memory=16 * KB)))
    for name, stride in (("one place", 0), ("a place each", 1), ("a line each", 32)):
        def atomics(b, stride=stride):
            b.host.ask("buffer", id="atoms", bytes=4 * MB)
            return b.time("add_one", 1 << 16 if not stride else 1 << 18, {"0": {"buffer": "atoms"}, "2": two(4, stride)}, samples=11)
        out.append((f"atomic/{name}", atomics))
    for turns in (0, 64):
        out.append((f"barrier/{turns}", lambda b, t=turns: b.time("barriers", 1 << 18, {"2": two(t, 3)}, samples=15)))
        out.append((f"sums/{turns}", lambda b, t=turns: b.time("sums", 1 << 19, {"2": two(t, 3)}, samples=15)))
    return out


def middle(rows, key="ratio"):
    return statistics.median(r[key] for r in rows)


def costs(kept) -> dict:
    """What each kind of work costs, in references: the time of 2^17 threads doing 512 multiply-adds each. The whole GPU's throughput, so cores and clock are already in it.

    An operation is one lane's. `device` and `group` are for each byte, `barrier` and `simd` for each thread that takes part.
    """
    got, price, latency = kept["got"], {}, {}
    empty = middle(got[f"launch/{1 << 20}"]) / (1 << 20)                     # what starting a thread costs
    for name, _, _, _, many, with_ in OPS:
        if f"op/{name}" not in got:
            continue
        n = 1 << 20 if name in ("float", "half", "int") else 1 << 19
        each = (middle(got[f"op/{name}"]) - empty * n) / (n * STEPS * TURNS)
        price[name] = max(0.0, (each - sum(price[k] * c for k, c in with_.items())) / many)
        latency[name] = max(0.0, middle(got[f"latency/{name}"]) - middle(got["launch/1"])) / (STEPS * TURNS)
    small = got[f"read/{8 * KB}"]
    price["device"] = middle(small) / small[0]["bytes"]
    price["store"] = middle(got[f"write/{8 * KB}"]) / got[f"write/{8 * KB}"][0]["bytes"]
    price["group"] = max(0.0, middle(got["group read"]) - empty * (1 << 19)) / ((1 << 19) * 128 * 16)
    price["atomic"] = max(0.0, middle(got["atomic/a line each"]) - empty * (1 << 18)) / ((1 << 18) * 4)
    price["barrier"] = max(0.0, middle(got["barrier/64"]) - middle(got["barrier/0"])) / ((1 << 18) * 64)
    price["simd"] = max(0.0, middle(got["sums/64"]) - middle(got["sums/0"])) / ((1 << 19) * 64)
    return {"chip": kept["chip"]["name"], "cores": kept["cores"], "system": kept["chip"]["system"], "when": max(r["when"] for rows in got.values() for r in rows),
            "price": price, "chain": latency, "thread": empty, "dispatch": middle(got["launch/1"], "seconds"),
            "reference_cycles": statistics.median(r["ref"] * r["hz"] for r in got["clock"] if r["hz"]),
            "read": {str(s): got[f"read/{s}"][0]["bytes"] / middle(got[f"read/{s}"], "seconds") for s in SIZES},
            "read_ratio": {str(s): middle(got[f"read/{s}"]) / got[f"read/{s}"][0]["bytes"] for s in SIZES}}


def known(name) -> dict | None:
    """The costs measured on a chip: this Mac's own when it has been measured here, else what came with the tool."""
    f, shipped = saved(name), HERE / "costs" / f"{name.lower().replace(' ', '_')}.json"
    if f.exists():
        kept = json.loads(f.read_text())
        if all(kept["got"].get(n) for n, _ in jobs()):
            return costs(kept)
    return json.loads(shipped.read_text()) if shipped.exists() else None


def saved(name=None) -> Path:
    return R.CACHE / f"facts-{(name or 'gpu').lower().replace(' ', '-')}.json"


def turn(seconds, only=None) -> bool:
    """Measures what is still missing for `seconds`. True when something is left."""
    R.CACHE.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=R.CACHE) as tmp:
        b = Bench(tmp)
        try:
            chip = b.host.ask("info")
            f = saved(chip["name"])
            kept = json.loads(f.read_text()) if f.exists() else {"chip": chip, "cores": R.cores(), "clocks": R.clocks(), "got": {}}
            end = time.monotonic() + seconds
            for name, how in jobs():
                rows = kept["got"].setdefault(name, [])
                if len(rows) >= 3 or only and not name.startswith(only):       # three separate rounds, so that the spread holds other moments too
                    continue
                if time.monotonic() > end:
                    return True
                row = how(b)
                rows.append({**row, "when": datetime.date.today().isoformat(), "load": round(os.getloadavg()[0], 1)})
                f.write_text(json.dumps(kept, indent=1))
                print(name, f"{row['seconds'] * 1e6:.3f} us, {row['ratio']:.5g} references ({row['ratio_low']:.4g} to {row['ratio_high']:.4g}), {(row['hz'] or 0) / 1e6:.0f} MHz", flush=True)
            return any(len(kept["got"].get(n, [])) < 3 for n, _ in jobs() if not only or n.startswith(only))
        finally:
            b.host.close()
            b.meter.close()


if __name__ == "__main__":
    if "--turn" in sys.argv:
        raise SystemExit(0 if turn(25, sys.argv[sys.argv.index("--only") + 1] if "--only" in sys.argv else None) else 1)
    print(__doc__)
