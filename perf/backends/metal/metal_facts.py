"""Measures this Mac's GPU with small kernels whose cost follows from one thing each. What comes out prices the causes in metal_explain.py and fills chips/ID.json.

    python3 perf/backends/metal/metal_facts.py --turn      # measures for about half a minute, saves, and ends with 3 while something is left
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


MEMORY = f"""
kernel void one_step(device uint *out [[buffer(0)]], constant K &k [[buffer(1)]], uint i [[thread_position_in_grid]]) {{
    const float b = k.b, c = k.c; float v = float(i) * 1e-7f + b;
    for (uint t = 0; t < {STEPS * TURNS}; t++) v = fma(v, b, c);
    if (v == float(k.z + 12345)) out[i & 1023] = 1;
}}
""" + """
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
    out.append(("loop", lambda b: b.time("one_step", 1 << 19, {"0": {"buffer": "out"}, "1": R.raw(CONST)})))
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
    price["turn"] = max(0.0, (middle(got["loop"]) - empty * (1 << 19)) / ((1 << 19) * STEPS * TURNS) - price["float"] - 2 * price["int"])      # beside its counter and comparison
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


SAYS = {"float": "Multiply-adds of 32-bit fractions", "half": "Multiply-adds of 16-bit fractions", "int": "32-bit additions and exclusive ors", "mul": "32-bit multiplications", "idiv": "32-bit divisions",
        "fdiv": "Divisions of fractions", "sqrt": "Square roots", "rsqrt": "Reciprocal square roots", "sin": "Sines", "exp": "Exponentials", "exp2": "Powers of two", "log2": "Logarithms",
        "convert": "Conversions between whole numbers and fractions"}
TURN = "python3 perf/backends/metal/metal_facts.py --turn"


def chip(kept) -> dict:
    """The document for chips/ID.json (chips/FORMAT.md) from what was measured."""
    got, c, name, cores = kept["got"], costs(kept), kept["chip"]["name"] + " GPU", kept["cores"]
    cycles, day, facts, curves = c["reference_cycles"], c["when"], [], []

    def fact(unit, what, value, unit_of, low=None, high=None, note="", kind="measured", source=TURN):
        row = {"unit": unit, "name": what, "value": value, "unit_of": unit_of, "kind": kind, "source": source}
        if kind == "measured":
            row.update(spread=sorted((low, high)) if low is not None else None, when=day, on=name)
        if note or low is None and kind == "measured":
            row["note"] = note or "Read from Metal, so there is no spread."
        facts.append(row)

    def spread(row_name, f, key="ratio"):
        """The value of `f` at the middle of all rounds, and at the lowest and highest round."""
        rows = [r[key] for r in got[row_name]]
        return [round(f(x), 4) for x in (statistics.median(rows), min(rows), max(rows))]
    info = "Metal's MTLDevice and MTLComputePipelineState, by perf/backends/metal/metal_host.m"
    fact("gpu", "Cores", cores, "cores", source="ioreg, gpu-core-count")
    fact("gpu", "Architecture's name", kept["chip"]["architecture"], None, source=info)
    fact("core", "Threads in a SIMD group", 32, "threads", source=info, note="threadExecutionWidth of every kernel tried here.")
    fact("core", "Threads in a threadgroup, at most", 1024, "threads", source=info, note="A kernel that needs many registers gets fewer.")
    fact("group", "Threadgroup memory for a kernel, at most", kept["chip"]["group_memory"], "bytes", source=info)
    table = sorted(set(kept["clocks"].values()))
    if table:
        fact("gpu", "Lowest and highest clock", f"{table[0] / 1e6:.0f} to {table[-1] / 1e6:.0f} MHz", None, source="ioreg, voltage-states9",
             note=f"{len(table)} steps. The table is private to macOS and not documented. macOS raises the clock only while the GPU stays busy.")
    fact("gpu", "Hardware counters a program can read", "timestamps only", None, source="MTLDevice.counterSets", note="Metal offers one counter set here, `timestamp`, and only at the edges of a compute pass, not of a dispatch.")
    empty = c["thread"]
    for op, _, _, _, many, with_ in OPS:
        n = 1 << 20 if op in ("float", "half", "int") else 1 << 19
        other = sum(c["price"][k] * w for k, w in with_.items())
        rate = [round(1 / (((x - empty * n) / (n * STEPS * TURNS) - other) / many * cycles * cores), 3) if (x - empty * n) / (n * STEPS * TURNS) > other else None
                for x in (middle(got[f"op/{op}"]), min(r["ratio"] for r in got[f"op/{op}"]), max(r["ratio"] for r in got[f"op/{op}"]))]
        note = "Lanes that finish one in a cycle, with the GPU full of threads." + (f" The time of {' and '.join(f'{w} {k}' for k, w in with_.items())} operations beside each was taken off." if with_ else "")
        if rate[0] and rate[0] < 1000:
            fact("alu", SAYS[op], rate[0], "a core and cycle", min(x for x in rate if x), max(x for x in rate if x), note)
        else:
            fact("alu", SAYS[op], None, None, kind="unknown", note="The loop took no longer than the same loop without them, so they ran beside other work.")
        chain = c["chain"][op] * cycles
        rows = [max(0.0, r["ratio"] - middle(got["launch/1"])) / (STEPS * TURNS) * cycles for r in got[f"latency/{op}"]]
        fact("alu", f"{SAYS[op]}: one step after another", round(chain, 2), "cycles", round(min(rows), 2), round(max(rows), 2),
             f"One SIMD group alone, each step waiting for the last. A step has {many} of them" + (f" and {', '.join(f'{w} {k}' for k, w in with_.items())}." if with_ else "."))
    fact("alu", "A turn of a loop, beside its counter and comparison", round(c["price"]["turn"] * cycles * cores, 5), "cycles of a core for one lane", *[
        round(max(0.0, (f(r["ratio"] for r in got["loop"]) - empty * (1 << 19)) / ((1 << 19) * STEPS * TURNS) - c["price"]["float"] - 2 * c["price"]["int"]) * cycles * cores, 5) for f in (min, max)],
         "A loop with one multiply-add a turn and a fixed number of turns, less those operations at their best.")
    us = spread("launch/1", lambda x: x * 1e6, "seconds")
    fact("front", "An empty dispatch of one thread", us[0], "microseconds", us[1], us[2], "From Metal's GPU start to its GPU end of a command buffer. The clock moves it.")
    trip = [(r["encode"] + r["queue"] + r["seconds"] + r["notify"]) * 1e6 for r in got["launch/1"]]
    fact("front", "The same, as the program sees it", round(statistics.median(trip), 1), "microseconds", round(min(trip), 1), round(max(trip), 1), "Building the command buffer, handing it over, and waiting until the program knows. How busy the Mac is moves it.")
    start = spread(f"launch/{1 << 20}", lambda x: (1 << 20) / (x * cycles))
    fact("front", "Threads started", start[0], "a cycle", min(start), max(start), "An empty kernel of 1,048,576 threads in threadgroups of 1024.")
    small = spread("launch/small groups", lambda x: (1 << 15) / (x * cycles))
    fact("front", "Threadgroups of 32 started", small[0], "a cycle", min(small), max(small))
    per = spread("group read", lambda x: (1 << 19) * 128 * 16 / (max(1e-9, x - empty * (1 << 19)) * cycles * cores))
    fact("group", "Read", per[0], "bytes a core and cycle", min(per), max(per))
    turns = 4096
    zero = middle(got["group chase/0"])
    late = spread(f"group chase/{turns}", lambda x: (x - zero) / turns * cycles)
    fact("group", "Load latency", late[0], "cycles", min(late), max(late), "One thread, each address coming out of the load before.")
    for key, what in (("one place", "Atomic additions to one place"), ("a place each", "Atomic additions, a place for each thread"), ("a line each", "Atomic additions, a cache line for each thread")):
        n = (1 << 16 if key == "one place" else 1 << 18) * 4
        r = spread(f"atomic/{key}", lambda x, n=n: n / (x * cycles))
        fact("l2", what, r[0], "a cycle, whole GPU", min(r), max(r))
    b0 = middle(got["barrier/0"])
    r = spread("barrier/64", lambda x: max(0.0, x - b0) / ((1 << 18) * 64) * cycles * cores * 1024)
    fact("core", "A threadgroup barrier of 1024 threads", r[0], "cycles of a core", min(r), max(r), "What a full core loses to it, not how long a thread waits.")

    def curve(unit, what, y, prefix, f, note):
        curves.append({"unit": unit, "name": what, "x": "bytes", "y": y, "points": [[s, round(f(got[f"{prefix}/{s}"]), 3)] for s in SIZES], "kind": "measured", "source": TURN, "when": day, "on": name, "note": note})
    curve("memory", "Load latency by size", "nanoseconds", "chase", lambda r: middle(r, "seconds") * 1e9, "One thread follows a random ring with a place every 128 bytes. The clock of the GPU moves the first part of it.")
    curve("memory", "Load latency by size, in cycles", "cycles", "chase", lambda r: middle(r) * cycles, "The same in the GPU's cycles, counted by a reference loop beside each run.")
    for what, title in (("read", "Read by all cores, by size"), ("write", "Written by all cores, by size")):
        curve("memory", title, "GB/s", what, lambda r: r[0]["bytes"] / middle(r, "seconds") / 1e9, "All cores share one window of this size, 16 bytes a lane and access, neighbouring lanes at neighbouring addresses.")
    why_not = "Apple doesn't publish it, and Metal gives no counter that would show it."
    for unit, what in (("core", "Instruction set"), ("core", "Registers of a thread"), ("core", "SIMD groups a core holds at once"), ("l1", "Ways, and what it drops first"), ("alu", "Pipelines, and which operations run side by side")):
        fact(unit, what, None, None, kind="unknown", source="Not published, and not measured here", note=why_not)
    units = [("gpu", "GPU", None, 1, "Shares the chip's memory with the CPU cores, so nothing has to be copied between them."), ("front", "Dispatch", "gpu", 1, "Takes command buffers and hands threadgroups to the cores."),
             ("core", "GPU core", "gpu", cores, "Runs threads 32 at a time, as SIMD groups."), ("alu", "Arithmetic", "core", None, "What a core computes with. Apple doesn't publish how it is divided."),
             ("group", "Threadgroup memory", "core", None, "Memory the threads of a threadgroup share. A program fills it itself."), ("l1", "First cache", "core", None, "Its size shows as the first step of the latency curve."),
             ("l2", "Shared cache", "gpu", None, "All cores of the GPU share it."), ("memory", "System cache and memory", "gpu", None, "Shared with the CPU cores and everything else on the chip.")]
    return {"id": CHIP[kept["chip"]["name"]], "name": name, "maker": "Apple", "kind": "gpu", "page": None,
            "about": "Measured through Metal, which gives a program a timestamp and no other counter. Cycles come from a loop of known length beside each run. The clock is macOS's own reading, so a rate can be about 1% off: 128.7 multiply-adds a cycle is probably 128.",
            "units": [{"id": i, "name": n, "parent": p, "count": k, "about": a} for i, n, p, k, a in units], "facts": facts, "curves": curves}


def write():
    kept = json.loads(saved("Apple M3").read_text())
    (HERE / "costs").mkdir(exist_ok=True)
    (HERE / "costs" / "apple_m3.json").write_text(json.dumps(costs(kept), indent=1) + "\n")
    d = chip(kept)
    f = HERE.parents[2] / "chips" / f"{d['id']}.json"
    old = json.loads(f.read_text()) if f.exists() else {}
    if "memory" in old:                         # written by hand from the curves
        d["memory"] = old["memory"]
    f.write_text(json.dumps(d, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"Wrote {f}. Check it: python3 chips/check.py {d['id']}")


if __name__ == "__main__":
    if "--turn" in sys.argv:
        raise SystemExit(3 if turn(25, sys.argv[sys.argv.index("--only") + 1] if "--only" in sys.argv else None) else 0)
    if "--write" in sys.argv:
        raise SystemExit(write())
    print(__doc__)
