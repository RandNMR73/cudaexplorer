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
    # L2 alone: the same lines in another order, spread over more pages, and more and more of them. "BUSY=3 " keeps three other cores awake
    "order-p": ["P order 25 " + " ".join(f"1024:{w}:0" for w in (1, 2, 4, 8, 16, 32, 64)) + " " + " ".join(f"1024:0:{p}" for p in (128, 160, 192, 256, 384, 512, 768, 1024, 1536, 2048, 4096))],
    "fill-p": ["P order 12 " + " ".join(f"{k}:{w}:0" for k in (256, 512, 1024, 2048, 3072, 4096, 6144, 8192, 10240, 12288, 14336, 16384) for w in (1, 128, 0))],
    "cores-p": [f"{b}P order 25 1024:1:0 1024:0:0 2048:128:0" for b in ("", "BUSY=1 ", "BUSY=3 ")],
    "half-p": ["P half 20 1024:1:8 1024:1:56 1024:1:64 1024:1:120 1024:256:8 1024:256:64 1024:256:120 96:0:0 192:0:0 192:0:64"],
    "half-e": ["E half 20 512:1:8 512:1:56 512:1:64 512:1:120 512:128:8 512:128:64 512:128:120 48:0:0 96:0:0 96:0:64"],
    "memory-p": ["P order 12 49152:1:0 49152:0:0 98304:0:0"],
    "memory-e": ["E order 6 24576:1:0 24576:0:0"],
    "order-e": ["E order 20 " + " ".join(f"512:{w}:0" for w in (1, 2, 4, 8, 32)) + " " + " ".join(f"512:0:{p}" for p in (128, 192, 256, 384, 512, 1024))],
    "fill-e": ["E order 12 " + " ".join(f"{k}:{w}:0" for k in (128, 256, 512, 768, 1024, 1536, 2048, 3072, 4096) for w in (1, 128))],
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
                    busy, _, does = line.rpartition("BUSY=")
                    busy, does = does.split(" ", 1) if _ else ("0", line)
                    out = subprocess.run([f"{tmp}/measure", *does.split()], env={**os.environ, "BUSY": busy}, capture_output=True, text=True, timeout=58).stdout
                except subprocess.TimeoutExpired as e:
                    out = (e.stdout or b"").decode()
                    print(f"{part}: stopped after 58 seconds; what it had by then is kept")
                keep(store, line, out, load)


def keep(store, line, out, load):
    when = datetime.date.today().isoformat()
    with store.open("a") as f:
        for x in out.splitlines():
            if x.startswith("{") and x.endswith("}"):
                f.write(json.dumps({"run": line, "core": line.split(" ", 1)[1][0] if line.startswith("BUSY=") else line[0], "when": when, "at": datetime.datetime.now().strftime("%H:%M:%S"), "load": load, **json.loads(x)}) + "\n")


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


def groups(cores):
    """[[4, 5], [6, 7]] from {core: samples}: cores whose middle samples lie within 8% of the next belong together. Too few samples of a core say nothing."""
    middle = sorted((statistics.median(v), c) for c, v in cores.items() if c >= 0 and len(v) >= 8)
    out, last = [], 0.0
    for at, c in middle:
        if out and at <= last * 1.08:
            out[-1].append(c)
        else:
            out.append([c])
        last = at
    return [sorted(g) for g in out]


def named(g):
    return ("core " if len(g) == 1 else "cores ") + ", ".join(map(str, g[:-1])) + (" and " if len(g) > 1 else "") + str(g[-1])


class Order:
    """The samples of `order`: the same loads in another order, over more pages, of more data. Only those that say which core they ran on, and stayed there."""

    def __init__(self, samples, core):
        self.all = [x for x in samples.all if x["what"] == "order" and x["core"] == core and x.get("on_core", -1) >= 0]
        at = {}
        for x in self.all:
            if x["window"] == 1 and x["x"] == (1 << 20 if core == "P" else 1 << 19):
                at.setdefault(x["on_core"], []).append(x["cycles"])
        self.groups = groups(at)
        if len(self.groups) < 2:    # no difference seen between cores: every sample counts, also those of cores with few
            self.groups = [sorted({x["on_core"] for x in self.all})] if self.all else []

    def of(self, size, window, pages=None, group=None):
        """The samples of one case, lowest first. window None: all lines in one."""
        return sorted(x["cycles"] for x in self.all if abs(x["x"] - size) < size // 10 and (pages is None or x["pages"] == pages)
                      and (x["window"] == window if window else x["window"] == x["pages"]) and (group is None or x["on_core"] in group))

    def span(self, low, high):
        """From the middle sample of one case to that of the other, for each group of cores and over all: (value, to, [10th, 90th of 100], cases). None if a group lacks one."""
        cases, every = [], []
        for g in self.groups:
            a, b = (self.of(size, window, size >> 14, g) for size, window in (low, high))    # as many pages as the lines fill, or the TLB's cost would be in it
            if len(a) < 8 or len(b) < 8:
                return None
            cases.append({"on": named(g), "value": round(statistics.median(a), 1), "to": round(statistics.median(b), 1)})
            every += a + b
        if not cases:
            return None
        every.sort()
        ends = [round(every[int(q * (len(every) - 1))], 1) for q in (.1, .9)]
        return min(c["value"] for c in cases), max(c["to"] for c in cases), ends, cases if len(cases) > 1 else []


def low(v):
    return round(v[0], 1), [round(v[0], 1), round(statistics.median(v), 1)]


def write():
    id_, name = chip()
    s = Samples(HERE / "samples" / f"{id_}.jsonl")
    cmd = lambda part: f"python3 cache/measure.py {part}"  # noqa: E731

    def when(part):
        """The last day this part was run."""
        return max((x["when"] for x in s.all if x["run"] in PARTS.get(part, ())), default=s.when)

    def measured(value, unit, part, spread=None, note=None):
        return {"value": value, "unit": unit, "kind": "measured", "source": cmd(part), "spread": spread, "when": when(part), "on": name, **({"note": note} if note else {})}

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
        # 1.5 times as many lines as the first cache has room for, one word of each: they fit when every other word lies in a second half, so a half is a line of its own there
        one = {off: sorted(x["cycles"] for x in s.all if x["what"] == "half" and x["core"] == core and x["gap"] == 0 and x["offset"] == off and x["x"] == l1 * 3 // 2) for off in (0, 64)}
        # The lowest quarter, not the middle: on a performance core even 96 KB, which fits either way, takes 4 cycles in some samples and 10 to 14 in others, and why isn't known.
        # Such a sample can only be too dear: at 4 cycles every load hit. (Chosen after the first 20 samples of each had shown that.)
        line1, line1_ = 128, line
        if min(map(len, one.values())) >= 8 and one[64][len(one[64]) // 4] < 4.4 and one[0][0] > 8:
            line1 = 64
            hit = sum(v < 4.4 for v in one[64])
            line1_ = measured(64, "bytes", f"half-{k}", None, f"One word of each of {l1 * 3 // 256:,} pieces of 128 bytes, half as many again as there would be places: {one[0][0]:.1f} cycles a load or more if all lie in first halves, "
                              f"but 4.0 in {hit} of {len(one[64])} samples if every other page uses second halves. So each half has a place of its own. sysctl hw.cachelinesize says 128; that holds for L2. Whether cores take 64 or 128 bytes from each other wasn't looked at: keep what threads write 128 bytes apart.")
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
               "count": doc("physicalcpu", ""), "shared_by": {**documented(1, "core", "sysctl hw.cacheconfig")}, "size": doc("l1dcachesize"), "line": line1_}
        if ways:
            l1d["ways"] = measured(ways[0], "", "ways", None, f"{ways[0]} lines {ways[1] // 1024} KB apart fit, {ways[0] + 1} don't.")
            l1d["sets"] = measured(l1 // line1 // ways[0], "", "ways", None, "From the size, the line and the ways.")
        if inside:
            v = sorted(x for t in inside for x in t)
            l1d["latency"] = measured(*[low(v)[0], "cycles", f"latency-{k}", low(v)[1]], LOW)
        l1d["bandwidth"] = band("read", 1, 0.0625 if core == "P" else 0.0312)
        l1d["replacement"] = unknown("None of the four rules the simulator knows. With nine lines for each set of eight, dropping the one unused longest or its tree of bits would miss 98% of the time, first in first out 25% and chance 22%. The measured time fits about 39% (python3 cache/compare.py 'just over L1')." if (id_, core) == ("apple_m3", "P") else "Not looked for.")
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
            l2_["ways"] = unknown(f"Looked for with {cmd('group-' + k)}, but no search found a set of lines that push another one out and still did when asked again.")
        if mid:
            l2_["latency"] = measured(low(sorted(mid))[0], "cycles", f"latency-{k}", low(sorted(mid))[1], "From first asking to having it, a page at a time, 512 KB to 2 MB. " + LOW)
        o = Order(s, core)
        got = o.span((1 << 20, 1), (2 << 20, 128)) if core == "P" else o.span((1 << 19, 1), (1 << 19, None))
        if got:
            l2_["latency"] = {**measured(got[0], "cycles", f"cores-{k}" if core == "P" else "order-e", got[2], "From lines asked for a page at a time to lines in any order, each the middle of its samples; the spread is from the 10th to the 90th of a hundred. Finding the page isn't in it."), "to": got[1], **({"cases": got[3]} if got[3] else {})}
        if core == "P":    # a sample of 48 MB lasts so long that most change core on the way, so here all count that kept to the performance cores
            ns["mem"] = [sorted(x["cycles"] for x in s.all if x["what"] == "order" and x["core"] == "P" and x["x"] == 48 << 20 and (x["window"] == 1) == near) for near in (True, False)]
        for g in o.groups or [None]:
            for what, w in (("a page at a time", 1), ("any order within 128 pages", 128)):
                pts = [[b, round(statistics.median(v), 1)] for b in sorted({x["x"] for x in o.all if x["window"] == min(w, x["pages"]) and x["x"] % 131072 == 0 and x["pages"] == x["x"] // 16384 and x["x"] <= l2}) for v in [o.of(b, min(w, b // 16384), b // 16384, g)] if len(v) >= 3]
                if len(pts) > 3:
                    curves.append({"unit": f"{k}_core", "name": f"Load latency by how much of L2 is in use, {word.lower()} core, middle sample", "series": what + (f", {named(g)}" if len(o.groups) > 1 else ""), "levels": [f"{k}_l1d", f"{k}_l2"], "x": "bytes", "y": "cycles", "points": pts,
                                   "source": cmd(f"fill-{k}"), "kind": "measured", "when": when(f"fill-{k}"), "on": name})
        l2_["bandwidth"] = band("read", 1, 2.0)
        memory.append(l2_)
        memory.append({"id": f"{k}_l1i", "name": "L1 instructions", "kind": "cache", "holds": "instructions", "next": f"{k}_l2", "count": doc("physicalcpu", ""), "size": doc("l1icachesize"), "line": line, "about": "Holds the program's code; its data never goes in."})
        page_ = documented(int(sysctl("hw.pagesize")), "bytes", "sysctl hw.pagesize")
        t1 = {"id": f"{k}_tlb1", "name": "First TLB", "kind": "tlb", "next": f"{k}_tlb2", "for": f"{k}_l1d", "count": doc("physicalcpu", ""), "shared_by": documented(1, "core", "each core translates for itself"), "line": page_,
              "size": measured(fit, "pages", "pages", [fit, spill - 1], f"{fit} pages show no extra cost and {spill} do."), "about": "Where a page is in memory, for the pages used last."}
        after = min(v[0] for n, v in pages.items() if n > spill)
        t1["latency"] = measured(round(after - base, 1), "cycles more when it misses", "pages", [round(after - base, 1), round(after - base, 1)])
        t2 = {"id": f"{k}_tlb2", "name": "Second TLB", "kind": "tlb", "next": None, "count": doc("physicalcpu", ""), "shared_by": documented(1, "core", "each core translates for itself"), "line": page_, "about": "Asked when the first one doesn't have the page. After it the core has to look in memory."}
        if tlb2:
            t2["size"] = {"value": tlb2[0], "unit": "pages", "kind": "measured", "source": "python3 explorer.py ask 'ldr x0, [x1, x0]' (the instruction atlas's measurement)", "spread": tlb2[1], "when": "2026-12-23", "on": name, "note": f"Seen here too: {max(second)} pages still fit." if second else ""}
        memory += [t1, t2]
        series = f"{word} core"
        base_c = {"kind": "measured", "when": when(f"latency-{k}"), "on": name}
        for what, t in (("any order", lat), ("a page at a time", page)):
            if t:
                curves.append({"unit": f"{k}_core", "name": f"Load latency by size, {word.lower()} core", "series": what, "levels": [f"{k}_l1d", f"{k}_l2"], "x": "bytes", "y": "cycles", "points": [[x, round(v[0], 2)] for x, v in t.items()], "source": cmd(f"latency-{k}"), **base_c})
        st = s.table(core, "stride")
        for sign, what in ((1, f"{series}, forwards"), (-1, f"{series}, backwards")):
            pts = [[abs(x) // 128, round(statistics.median(v), 1)] for x, v in st.items() if x * sign > 0]    # the middle: a low one may have met lines left over from before
            if pts:
                curves.append({"unit": f"{k}_core", "name": "Load latency by step, out of all caches", "series": what, "x": "lines from one load to the next", "y": "cycles", "points": sorted(pts), "source": cmd(f"stride-{k}"), **base_c})
        ns[k] = {"far": sorted(far), "near": sorted(near)}
    memory.append({"id": "slc", "name": "System cache", "kind": "cache", "next": "mem", "count": unknown("Apple names one system cache for the chip; macOS doesn't report it."), "line": unknown("Not looked for."),
                   "size": unknown("Apple doesn't state it and macOS doesn't report it. The latency beyond L2 rises slowly from 16 to 40 MB instead of in a step, so a size can't be read off it: L2, this cache and other programs all blur it."),
                   "latency": unknown("It never stands alone in the curve."), "about": "In front of memory, shared by the processor, the graphics and everything else on the chip."})
    v, w = ns["p"]["far"], ns["p"]["near"]
    four = max((x["gbs"] for x in s.all if x["core"] == "P" and x["what"] == "read" and x.get("threads") == 4 and x["x"] > 1e8), default=None)
    mem = {"id": "mem", "name": "Memory", "kind": "main", "next": None, "count": documented(1, "", "sysctl hw.memsize"), "size": documented(int(sysctl("hw.memsize")) >> 30, "GB", "sysctl hw.memsize"), "about": "The chip's own LPDDR5."}
    if v:
        mem["latency"] = measured(low(v)[0], "cycles", "latency-p-big", low(v)[1], f"From a performance core, in any order, so finding the page is in it. A page at a time: {low(w)[0]}. From an efficiency core: {low(ns['e']['far'])[0]}." if w and ns["e"]["far"] else LOW)
    if min(map(len, ns["mem"])) >= 4:
        near, any_ = ns["mem"]
        every = sorted(near + any_)
        mem["latency"] = {**measured(round(statistics.median(near), 1), "cycles", "memory-p", [round(every[int(q * (len(every) - 1))], 1) for q in (.1, .9)],
                                     f"From 48 MB a page at a time, where neighbours are fetched ahead, to 48 MB in any order, each the middle of its samples ({len(near)} and {len(any_)}) from the performance cores. Finding the page is in it."), "to": round(statistics.median(any_), 1)}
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
