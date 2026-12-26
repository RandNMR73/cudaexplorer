"""Measures this Mac's caches and writes them down.

    python3 cache/measure.py PART ...    run these parts and keep their samples in cache/samples/ID.jsonl (each part is under a minute)
    python3 cache/measure.py write       work out cache/chips/ID.json from all samples kept so far
    python3 cache/measure.py list        the parts

Every number is the lowest of its samples: another program can slow a load down and can't speed it up. The spread goes up to the middle sample, so a wide one means the Mac was busy.
Steps are the exception: a run can meet lines an earlier one left in L2, so there the middle sample counts.
"""
from __future__ import annotations

import datetime
import json
import os
import statistics
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
STRIDES = "1 -1 2 -2 3 -3 4 -4 5 6 7 8 -8 10 12 16 -16 20 24 32 -32 48 64 -64 80 96 128 -128 160 256"
PARTS = {
    "ways": ["P ways 3 16384 12", "P ways 3 8192 12", "E ways 3 16384 12", "E ways 3 8192 12"],
    "latency-p": ["P latency 4 16 32 64 96 112 128 144 160 192 256 512 1024 2048 4096 6144 8192"],
    "latency-p-big": ["P latency 1 10240 12288 14336 16384 18432 20480 24576 28672 32768 40960 49152 65536 131072"] * 3,
    "latency-e": ["E latency 3 16 32 48 64 96 128 256 512 1024 2048 3072 4096 5120 6144 8192 10240 12288 16384 24576 32768 65536"],
    "pages": ["P pages 3 32 64 96 128 144 160 176 192 256 512 1024 2048 2560 3072 3584 4096 8192", "E pages 3 32 64 96 128 160 192 224 256 512 1024 1536 2048 2560 3072 4096 8192"],
    "group-p": ["P group 8 48 200"],
    "group-e": ["E group 8 16 24"],
    "stride-p": ["P stride 4 " + STRIDES],
    "stride-e": ["E stride 3 " + STRIDES],
    "across": ["P across 4", "E across 3"],
    "stream": [f"{c} {w} {k} {mb}" for w in ("read", "write") for c, k, mb in (("P", 1, "0.0625 2 8 128"), ("P", 4, "0.0625 2 128"), ("E", 1, "0.0312 2 128"), ("E", 4, "0.0312 0.5 128"))],
    "pass": ["P pass P", "P pass E", "E pass E"],
}


def sysctl(name):
    return subprocess.run(["/usr/sbin/sysctl", "-n", name], capture_output=True, text=True).stdout.strip()


def chip():
    name = sysctl("machdep.cpu.brand_string")
    return name.lower().replace(" ", "_"), name


def run(parts):
    store = HERE / "samples" / f"{chip()[0]}.jsonl"
    store.parent.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory() as tmp:
        subprocess.run(["clang", "-O2", "-o", f"{tmp}/measure", str(HERE / "measure.c")], check=True)
        for part in parts:
            for line in PARTS[part]:
                load = round(os.getloadavg()[0], 1)
                try:
                    out = subprocess.run([f"{tmp}/measure", *line.split()], capture_output=True, text=True, timeout=58).stdout
                except subprocess.TimeoutExpired as e:
                    out = (e.stdout or b"").decode()
                    print(f"{part}: stopped after 58 seconds; what it had by then is kept")
                keep(store, line, out, load)


def keep(store, line, out, load):
    when = datetime.date.today().isoformat()
    with store.open("a") as f:
        for x in out.splitlines():
            if x.startswith("{") and x.endswith("}"):
                f.write(json.dumps({"run": line, "core": line[0], "when": when, "load": load, **json.loads(x)}) + "\n")


# ---------------------------------------------------------------- what the samples say

class Samples:
    def __init__(self, path):
        self.all = [json.loads(x) for x in path.read_text().splitlines() if x]
        self.when = max(x["when"] for x in self.all)

    def table(self, core, what, part=None, of="cycles"):
        """{x: [samples, lowest first]}"""
        out = {}
        for s in self.all:
            if s["core"] == core and s["what"] == what and (part is None or part in s["run"]) and s.get(of):
                out.setdefault(int(s["x"]), []).append(s[of])
        return {k: sorted(out[k]) for k in sorted(out)}


def low(v):
    return round(v[0], 1), [round(v[0], 1), round(statistics.median(v), 1)]


# What Apple's CPU optimization guide says of a chip that couldn't be found out here. The guide needs a developer account: this is what Jiajie Chen quotes from it.
GUIDE = {"apple_m3": {"p_ways": 16, "e_ways": 16, "slc": (8 << 20, 16, 128)}}


def guide(value, unit, name, note=None):
    return {"value": value, "unit": unit, "kind": "documented", "source": "https://jia.je/hardware/2024/12/26/apple-m1/", "by": "Apple's CPU optimization guide, as quoted by Jiajie Chen", "on": name, **({"note": note} if note else {})}


def write():
    id_, name = chip()
    told = GUIDE.get(id_, {})
    s = Samples(HERE / "samples" / f"{id_}.jsonl")
    cmd = lambda part: f"python3 cache/measure.py {part}"  # noqa: E731

    def measured(value, unit, part, spread=None, note=None):
        return {"value": value, "unit": unit, "kind": "measured", "source": cmd(part), "spread": spread, "when": s.when, "on": name, **({"note": note} if note else {})}

    def documented(value, unit, source, note=None):
        return {"value": value, "unit": unit, "kind": "documented", "source": source, **({"note": note} if note else {})}

    def unknown(why):
        return {"value": None, "unit": "", "kind": "unknown", "source": why}
    memory, curves, ns = [], [], {}
    LOW = "The lowest of the samples; the spread goes up to the middle one."
    for core, k, word, level in (("P", "p", "Performance", 0), ("E", "e", "Efficiency", 1)):
        ctl = lambda x: int(sysctl(f"hw.perflevel{level}.{x}"))  # noqa: B023,E731
        doc = lambda x, unit="bytes": documented(ctl(x), unit, f"sysctl hw.perflevel{level}.{x}")  # noqa: B023,E731
        line = documented(int(sysctl("hw.cachelinesize")), "bytes", "sysctl hw.cachelinesize")
        lat, page = s.table(core, "random"), s.table(core, "page at a time")
        l1, l2 = ctl("l1dcachesize"), ctl("l2cachesize")
        # ways: at the shortest step whose lines all fall into one set, the first count that doesn't fit is ways + 1
        ways = None
        for step in (8192, 16384):
            t = s.table(core, "lines", f" {step} ")
            base = min(v[0] for v in t.values() if v[0] > 3) if t else 0
            over = [n for n, v in t.items() if v[0] > base * 1.6]
            if over and all(n in over for n in t if n >= over[0]):
                ways = (over[0] - 1, step)
                break
        inside = [v for x, v in lat.items() if x <= l1 * 3 // 4]
        mid = [x for v in [page.get(x, []) for x in (524288, 1048576, 2097152)] for x in v]
        far = [x for b, v in lat.items() if b >= 2 * l2 for x in v]
        near = [x for b, v in page.items() if b >= 2 * l2 for x in v]
        rate = lambda what, n, mb: sorted((x["bytes_per_cycle"], x["gbs"]) for x in s.all if x["core"] == core and x["what"] == what and x.get("threads") == n and abs(x["x"] / 1048576 - mb) < 0.01)  # noqa: B023,E731

        def band(what, n, mb):
            v = rate(what, n, mb)  # noqa: B023
            return measured(round(v[-1][0], 1), "bytes a cycle", "stream", [round(v[len(v) // 2][0], 1), round(v[-1][0], 1)], f"Read by one core, the best of the samples; {rate('write', n, mb)[-1][0]:.1f} written.") if v else None  # noqa: B023
        pages = s.table(core, "pages")
        base = min(v[0] for v in pages.values())
        fit = max(n for n, v in pages.items() if v[0] < base * 1.15)
        spill = min(n for n, v in pages.items() if n > fit)
        second = [n for n, v in pages.items() if n > fit and v[0] < base * (8 if core == "P" else 6.5)]
        tlb2 = {"P": (3136, [3072, 3200]), "E": (2112, [2048, 2176])}[core] if id_ == "apple_m3" else None
        l1d = {"id": f"{k}_l1d", "name": "L1 data", "kind": "cache", "next": f"{k}_l2", "about": f"Each {word.lower()} core's own first cache.",
               "count": doc("physicalcpu", ""), "shared_by": {**documented(1, "core", "sysctl hw.cacheconfig")}, "size": doc("l1dcachesize"), "line": line}
        if ways:
            l1d["ways"] = measured(ways[0], "", "ways", None, f"{ways[0]} lines {ways[1] // 1024} KB apart fit, {ways[0] + 1} don't.")
            l1d["sets"] = measured(l1 // 128 // ways[0], "", "ways", None, "From the size, the line and the ways.")
        if inside:
            v = sorted(x for t in inside for x in t)
            l1d["latency"] = measured(*[low(v)[0], "cycles", f"latency-{k}", low(v)[1]], LOW)
        l1d["bandwidth"] = band("read", 1, 0.0625 if core == "P" else 0.0312)
        l1d["replacement"] = unknown("None of the four rules the simulator knows. With nine lines for each set of eight, dropping the one unused longest or its tree of bits would miss 98% of the time, first in first out 25% and chance 22%. The measured time fits about 39% (python3 cache/compare.py 'just over L1')." if (id_, core) == ("apple_m3", "P") else "Not looked for here, and no page read says it.")
        memory.append(l1d)
        groups = [x for x in s.all if x["core"] == core and x["what"] == "group" and x["ways"] and x["with"] > x["without"] * 1.5 > 0]
        found = statistics.multimode([x["ways"] for x in groups]) if groups else []
        l2_ = {"id": f"{k}_l2", "name": "L2", "kind": "cache", "next": "slc", "about": f"Shared by the {word.lower()} cores.", "count": documented(1, "", "sysctl hw.cacheconfig"),
               "shared_by": doc("cpusperl2", "cores"), "size": doc("l2cachesize"), "line": line}
        agree = [x["ways"] for x in groups].count(found[0]) if len(found) == 1 else 0
        if agree >= 3 and l2 // 128 % found[0] == 0:
            all_ = sorted(x["ways"] for x in groups)
            l2_["ways"] = measured(found[0], "", f"group-{k}", [all_[0], all_[-1]], f"The fewest lines that push another one out: {agree} of {len(all_)} searches found {found[0]}.")
        else:
            tried = f"ooked for with {cmd('group-' + k)}, but no search found a set of lines that push another one out and still did when asked again."
            l2_["ways"] = guide(told[f"{k}_ways"], "", name, "Not seen here: l" + tried) if f"{k}_ways" in told else unknown("L" + tried)
        if mid:
            l2_["latency"] = measured(low(sorted(mid))[0], "cycles", f"latency-{k}", low(sorted(mid))[1], "From first asking to having it, a page at a time, 512 KB to 2 MB. " + LOW)
        l2_["bandwidth"] = band("read", 1, 2.0)
        memory.append(l2_)
        memory.append({"id": f"{k}_l1i", "name": "L1 instructions", "kind": "cache", "holds": "instructions", "next": f"{k}_l2", "count": doc("physicalcpu", ""), "size": doc("l1icachesize"), "line": line, "about": "Holds the program's code; its data never goes in."})
        page_ = documented(int(sysctl("hw.pagesize")), "bytes", "sysctl hw.pagesize")
        def own(more, cores=f"sysctl hw.perflevel{level}.physicalcpu"):          # macOS counts the cores, and nothing says whose the TLBs are
            why = "Worked out: macOS doesn't list TLBs. One for each core is assumed, as every core translates its own addresses." + more
            return {"count": {**documented(ctl("physicalcpu"), "", cores, why), "kind": "modelled"}, "shared_by": {**documented(1, "core", cores, why), "kind": "modelled"}}
        t1 = {"id": f"{k}_tlb1", "name": "First TLB", "kind": "tlb", "next": f"{k}_tlb2", "for": f"{k}_l1d", **own(""), "line": page_,
              "size": measured(fit, "pages", "pages", [fit, spill - 1], f"{fit} pages show no extra cost and {spill} do."), "about": "Where a page is in memory, for the pages used last."}
        after = min(v[0] for n, v in pages.items() if n > spill)
        t1["latency"] = measured(round(after - base, 1), "cycles more when it misses", "pages", [round(after - base, 1), round(after - base, 1)])
        t2 = {"id": f"{k}_tlb2", "name": "Second TLB", "kind": "tlb", "next": None, **own(" On the M1 one author suspects that the whole cluster shares its second one."), "line": page_, "about": "Asked when the first one doesn't have the page. After it the core has to look in memory."}
        if tlb2:
            t2["size"] = {"value": tlb2[0], "unit": "pages", "kind": "measured", "source": "python3 explorer.py ask 'ldr x0, [x1, x0]' (the instruction atlas's measurement)", "spread": tlb2[1], "when": "2026-12-23", "on": name, "note": f"Seen here too: {max(second)} pages still fit." if second else ""}
        memory += [t1, t2]
        series = f"{word} core"
        base_c = {"kind": "measured", "when": s.when, "on": name}
        for what, t in (("any order", lat), ("a page at a time", page)):
            if t:
                curves.append({"unit": f"{k}_core", "name": f"Load latency by size, {word.lower()} core", "series": what, "levels": [f"{k}_l1d", f"{k}_l2"], "x": "bytes", "y": "cycles", "points": [[x, round(v[0], 2)] for x, v in t.items()], "source": cmd(f"latency-{k}"), **base_c})
        st = s.table(core, "stride")
        for sign, what in ((1, f"{series}, forwards"), (-1, f"{series}, backwards")):
            pts = [[abs(x) // 128, round(statistics.median(v), 1)] for x, v in st.items() if x * sign > 0]    # the middle: a low one may have met lines left over from before
            if pts:
                curves.append({"unit": f"{k}_core", "name": "Load latency by step, out of all caches", "series": what, "x": "lines from one load to the next", "y": "cycles", "points": sorted(pts), "source": cmd(f"stride-{k}"), **base_c})
        ns[k] = {"far": sorted(far), "near": sorted(near)}
    blur = "The latency beyond L2 rises slowly from 16 to 40 MB instead of in a step, so a size can't be read off it: L2, this cache and other programs all blur it."
    size, ways_, line_ = told.get("slc", (None, None, None))
    memory.append({"id": "slc", "name": "System cache", "kind": "cache", "next": "mem", "count": guide(1, "", name) if size else unknown("Apple names one system cache for the chip; macOS doesn't report it."),
                   "line": guide(line_, "bytes", name) if size else unknown("Not looked for."), "ways": guide(ways_, "", name) if size else None,
                   "size": guide(size, "bytes", name, "Not seen here. " + blur) if size else unknown("Apple doesn't state it and macOS doesn't report it. " + blur),
                   "latency": unknown("It never stands alone in the curve, and no page read gives it for this chip. On an M1, 7-cpu.com has 18 cycles and 10 to 15 ns."), "about": "In front of memory, shared by the processor, the graphics and everything else on the chip."})
    v, w = ns["p"]["far"], ns["p"]["near"]
    four = max((x["gbs"] for x in s.all if x["core"] == "P" and x["what"] == "read" and x.get("threads") == 4 and x["x"] > 1e8), default=None)
    mem = {"id": "mem", "name": "Memory", "kind": "main", "next": None, "count": documented(1, "", "sysctl hw.memsize"), "size": documented(int(sysctl("hw.memsize")) >> 30, "GB", "sysctl hw.memsize"), "about": "The chip's own LPDDR5."}
    if v:
        mem["latency"] = measured(low(v)[0], "cycles", "latency-p-big", low(v)[1], f"From a performance core, in any order, so finding the page is in it. A page at a time: {low(w)[0]}. From an efficiency core: {low(ns['e']['far'])[0]}." if w and ns["e"]["far"] else LOW)
    if four:
        mem["bandwidth"] = measured(round(four, 1), "GB/s", "stream", None, "Read by all four performance cores together, the best of three. Apple states 100 for the whole chip.")
    memory.append(mem)
    memory = [{k: v for k, v in m.items() if v is not None} for m in memory]
    notes = pattern(s)
    out = {"id": id_, "name": name, "kind": "cpu", "about": "Two kinds of core, each with its own first and second caches, and one system cache in front of memory.",
           "start": {"Performance core": "p_l1d", "Efficiency core": "e_l1d"}, "memory": memory, "curves": curves, "notes": notes}
    (HERE / "chips").mkdir(exist_ok=True)
    (HERE / "chips" / f"{id_}.json").write_text(json.dumps(out, indent=1) + "\n")
    print(f"cache/chips/{id_}.json: {len(memory)} levels, {len(curves)} curves")


def pattern(s):
    """What the steps, the pages and the handed-over line say, in words."""
    out = []
    a = {c: {w: s.table(c, w) for w in ("in a row", "pages shuffled", "lines shuffled too")} for c in "PE"}
    first = lambda t: next(iter(t.values()))[0] if t else None  # noqa: E731
    for c, word in (("P", "a performance"), ("E", "an efficiency")):
        x = [first(a[c][w]) for w in ("in a row", "pages shuffled", "lines shuffled too")]
        if all(x):
            out.append(f"Measured, {word} core reading 128 MB where each load waits for the last: {x[0]:.0f} cycles a load line after line, {x[1]:.0f} with the pages in random order, {x[2]:.0f} with the lines of each page shuffled too.")
    st = s.table("P", "stride")
    if st:
        middle, alone = {x // 128: statistics.median(v) for x, v in st.items()}, statistics.median(st.get(16384, [0]))
        yes, no = [sorted({abs(x) for x, v in middle.items() if abs(x) < 128 and (v < alone * .65) == want}) for want in (True, False)]
        out.append(f"Measured, a performance core's prefetchers: of the steps tried they follow {', '.join(map(str, yes))} lines, forwards and backwards, and none of {', '.join(map(str, no))}, nor a page or more. A step that isn't followed costs about {alone:.0f} cycles a load.")
        out.append("An efficiency core follows steps of 1 and 2 lines, forwards and backwards. For longer ones its samples lie too far apart to tell.")
    p = [s.table("P", "to P"), s.table("P", "to E"), s.table("E", "to E")]
    if all(p):
        x = [first(t) for t in p]
        out.append(f"Measured, a line handed to another core and back: {x[0]:.0f} cycles between two performance cores, {x[1]:.0f} between a performance and an efficiency core, {x[2]:.0f} between two efficiency cores.")
    return out


if __name__ == "__main__":
    if len(sys.argv) < 2 or sys.argv[1] == "list" or any(a not in PARTS and a != "write" for a in sys.argv[1:]):
        raise SystemExit(__doc__ + "\nParts: " + ", ".join(PARTS))
    if sys.argv[1] == "write":
        write()
    else:
        run(sys.argv[1:])
