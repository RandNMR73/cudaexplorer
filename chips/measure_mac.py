"""Writes chips/ID.json for the Apple chip in this Mac: what macOS says about it, what ask.py measures on it, and the instruction times the atlas kept.

    python3 chips/measure_mac.py            measure what isn't measured yet, then write the file. 10 to 30 minutes; best while the Mac is idle
    python3 chips/measure_mac.py --again    measure everything afresh
    python3 chips/measure_mac.py --turn         ask one part, about a minute, and save it; the next turn goes on from there. Ends with 1 when nothing is left
    python3 chips/measure_mac.py --first read,loads     begin with these of QUESTIONS below
    python3 chips/measure_mac.py --write    only write the file, from what was measured before

Every answer is kept beside the explorer's other files. What this Mac was too busy for
isn't known until the next run asks it again.
"""
from __future__ import annotations

import json
import math
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import cli  # noqa: E402
import elsewhere  # noqa: E402

ask, ROOT = cli.ask, Path(__file__).resolve().parents[1]
PIECE = 6              # points asked at once
HOME = Path(os.environ.get("KERNEL_EXPLORER_HOME", Path.home() / ".cache/kernel-explorer"))
CORES = {"P": "Performance", "E": "Efficiency"}
CHASE = "ldr x0, [x1, x0]"
APART = {"size": "64M", "setup": "eor x4, x0, #0x2000000", "copies": 1}         # a second place, far from the first


def between(filler, sweep):
    """Two loads that miss, with something between them. While both are in the window at once they overlap."""
    return {"code": f"{CHASE}\n.rept {{n}}\n{filler}\n.endr\nldr x4, [x1, x4]\n.rept {{n}}\n{filler}\n.endr", "sweep": sweep, **APART}


POWERS = ",".join(f"{16 << i}K" for i in range(14))
READ = "add x9, x1, x0\nldp q0, q1, [x9]\nldp q2, q3, [x9, #32]\nldp q4, q5, [x9, #64]\nldp q6, q7, [x9, #96]\nadd x0, x0, #128\nand x0, x0, x2"
QUESTIONS = {
    "load": {"code": CHASE, "size": "8K..128M"},
    "pages": {"code": CHASE, "size": "1M..256M", "step": "16K"},
    "guess": {"code": CHASE, "size": "12K", "copies": 96},
    "tlb1": {"code": CHASE, "size": "2M..4M:128K", "step": "16K"},
    "tlb2": {"code": CHASE, "size": "24M..64M:2M", "step": "16K"},
    "read": {"code": READ, "size": POWERS},
    "write": {"code": READ.replace("ldp", "stp"), "size": POWERS},
    "forward": {"code": "str x4, [x1]\nldr x4, [x1]"},
    "nops": between("nop", "n=100..3000:100"),
    "adds": between("add x5, x6, x7", "n=20..780:20"),
    "vectors": between("fadd v5.4s, v6.4s, v7.4s", "n=20..780:20"),
    "loads": between("ldr x5, [x1]", "n=10..200:5"),
    "stores": between("str x5, [x1, #8]", "n=10..200:5"),
}


def step(points):
    """Where a curve climbs most, as (the middle, the last point before, the first after), or None when no climb stands out. In ratios, as every curve here goes on rising."""
    raw, xs = [math.log(p["cycles"]) for p in points], [p["x"] for p in points]
    ys = [sorted(raw[max(0, i - 1):i + 2])[1] if 0 < i < len(raw) - 1 else v for i, v in enumerate(raw)]       # a lone spike is another program, not the chip
    climbs = sorted(((ys[i + n] - ys[i], -n, i) for n in (1, 2) for i in range(len(ys) - n)), reverse=True)
    if len(ys) < 6 or climbs[0][0] < math.log(1.25):
        return None
    up, n, i = climbs[0]
    one = max((c for c in climbs if c[1] == -1 and i <= c[2] < i - n), default=None)
    if one and one[0] >= .7 * up:                       # nearly all of it lies between two neighbours
        up, n, i = one
    if any(c[0] > .6 * up for c in climbs if c[2] >= i - n or c[2] - c[1] <= i):
        return None
    return (xs[i] + xs[i - n]) / 2, xs[i], xs[i - n]


def leaves(points):
    """Where a curve first leaves its floor for good, in the same form."""
    low = min((p["cycles"] for p in points[:3]), default=0)
    for i in range(1, len(points) - 1):
        if all(p["cycles"] > 1.15 * low for p in points[i:]):
            return ((points[i - 1]["x"] + points[i]["x"]) / 2, points[i - 1]["x"], points[i]["x"]) if i > 1 else None
    return None


class Chip:
    def __init__(self, mac, asked):
        self.mac, self.asked, self.units, self.facts, self.curves = mac, asked, [], [], []

    def unit(self, id, name, parent, count, about, **more):
        self.units.append({"id": id, "name": name, "parent": parent, "count": count, "about": about, **more})

    def fact(self, unit, name, value, unit_of, kind, source, **more):
        self.facts.append({"unit": unit, "name": name, "value": value, **({"unit_of": unit_of} if unit_of else {}), "kind": kind, "source": source, **{k: v for k, v in more.items() if v not in (None, "", [])}})

    def said(self, unit, name, key, unit_of="bytes", note=None):
        self.fact(unit, name, int(ask.sysctl(key, "0")), unit_of, "documented", f"sysctl {key}", note=note)

    def unknown(self, unit, name, why, source="nothing found", level=None):
        self.fact(unit, name, None, None, "unknown", source, note=why, level=level)

    def got(self, key, core):
        g = self.asked.get(key, {}).get("cores", {}).get(core)
        return g, g or self.asked.get(key, {})

    def mark(self, d):
        return {"when": d["when"], "on": d["chip"]}

    def noise(self, key, g):
        """How busy other programs were, when that can matter: the question goes beyond L1."""
        far = key not in ("forward", "guess")
        return f"Other programs kept {g['busy']:.0%} of the cores busy meanwhile; an idle Mac may be a little quicker." if far and g.get("busy", 0) > .25 else ""

    def point(self, unit, name, key, core, x=None, per=None, unit_of="cycles", note=None, **more):
        """One point of an answer as a fact. per(cycles) turns cycles into something else, such as bytes a cycle."""
        g, d = self.got(key, core)
        if not g:
            return self.unknown(unit, name, d.get("refused", {}).get(core) or "Not measured yet.", "python3 chips/measure_mac.py", more.get("level"))
        p = next((p for p in g["points"] if p["x"] == x), None)
        if not p or not p["steady"]:
            return self.unknown(unit, name, "It didn't hold still while it was measured.", d["again"], more.get("level"))
        f = per or (lambda c: c)
        low, high = sorted((f(p["low"]), f(p["high"])))
        return self.fact(unit, name, round(f(p["cycles"]), 3), unit_of, "measured", d["again"], spread=[round(low, 3), round(high, 3)], note=" ".join(x for x in (note, x and x > self.mac["cores"][core]["l1d"] and self.noise(key, g)) if x), **self.mark(d), **more)

    def curve(self, unit, name, key, core, y="cycles", per=None, x="bytes", note=None):
        g, d = self.got(key, core)
        pts = [[p["x"], round((per or (lambda c: c))(p["cycles"]), 3)] for p in g["points"] if p["steady"]] if g else []
        if len(pts) > 1:
            left = len(g["points"]) - len(pts)
            note = " ".join(x for x in (note, self.noise(key, g), f"{left} point{'s' * (left > 1)} that didn't hold still {'are' if left > 1 else 'is'} left out." if left else "") if x)
            self.curves.append({"unit": unit, "name": name, "series": CORES[core] + " core", "x": x, "y": y, "points": pts, "kind": "measured", "source": d["again"], **self.mark(d), **({"note": note} if note else {})})

    def window(self, unit, name, key, core, what, note, each=1, find=step):
        g, d = self.got(key, core)
        if not g:
            return self.unknown(unit, name, d.get("refused", {}).get(core) or "Not measured yet.", "python3 chips/measure_mac.py")
        if g.get("missing"):
            return self.unknown(unit, name, "This Mac was too busy for part of the curve, so a step could be missed.", d["again"])
        at = find([p for p in g["points"] if p["steady"]])
        if not at:
            return self.unknown(unit, name, f"No clear step up to {g['points'][-1]['x'] // each:,} {what}.", d["again"])
        return self.fact(unit, name, round(at[0] / each), what, "measured", d["again"], spread=[at[1] // each, at[2] // each], note=note, **self.mark(d))


def instructions(c, unit, core, rows, timing, engine, set_):
    """Latency and rate of some forms, from the times the atlas keeps."""
    where = {"when": timing["date"], "on": timing["chip"]}
    for name, op in rows:
        f = timing["forms"].get(op, {})
        link = {"instructions": [f"{set_}/{engine.one(set_).of(op)}"]}
        source = f"python3 explorer.py isa --measure {link['instructions'][0].split('/')[1]}"
        lat = [x[core] for x in f.get("lat", []) if core in x and not x.get("atmost") and x.get("data") != "hard"]
        for what, got, unit_of, turn in ((f"{name}, latency", max(lat) if lat else None, "cycles", lambda v: v), (f"{name}, started a cycle", f.get("each", {}).get(core), "a cycle", lambda v: 1 / v)):
            if not got:
                c.unknown(unit, what, "Its time didn't settle, or it writes nothing another instruction can wait for." + ELSEWHERE_SAID.get(("_".join(timing["chip"].lower().split()), what), ""), source)
                continue
            ends = sorted((turn(got[0]), turn(got[0] * (1 + got[1]))))
            c.fact(unit, what, round(turn(got[0]), 3), unit_of, "measured", source, spread=[round(min(ends[0], round(turn(got[0]), 3)), 3), round(max(ends[1], round(turn(got[0]), 3)), 3)], note="The best sample; the spread goes to the middle one.", **where, **link)


CLOCKS = {"P": "voltage-states5-sram", "E": "voltage-states1-sram"}      # the power manager's tables: pairs of a clock and a voltage, 4 bytes each


def highest_clock(core, said=None):
    """(GHz, the table's name) of the fastest step macOS has for this kind of core, or (None, name). Nothing but that one table is read from ioreg's answer."""
    name = CLOCKS[core]
    if said is None:
        said = ask.subprocess.run(["/usr/sbin/ioreg", "-r", "-n", "pmgr", "-d1", "-w0", "-l"], capture_output=True, text=True).stdout
    m = ask.re.search(rf'"{name}" = <([0-9a-f]+)>', said)
    raw = bytes.fromhex(m[1]) if m and len(m[1]) % 16 == 0 else b""
    top = max((int.from_bytes(raw[i:i + 4], "little") for i in range(0, len(raw), 8)), default=0)
    top *= 1000 if top < 100_000_000 else 1                     # in Hz up to the M3, in kHz from the M4 on
    return (round(top / 1e9, 3), name) if 5e8 < top < 1e10 else (None, name)


def make(asked):
    mac = ask.here()
    c = Chip(mac, asked)
    timing = json.loads((ROOT / f"cpu/isa/data/timing/{mac['id']}.json").read_text()) if (ROOT / f"cpu/isa/data/timing/{mac['id']}.json").exists() else None
    old = json.loads((ROOT / f"cpu/isa/tests/costs_{mac['id']}.json").read_text()) if (ROOT / f"cpu/isa/tests/costs_{mac['id']}.json").exists() else None
    for core, n in (("P", 0), ("E", 1)):
        if core not in mac["cores"]:
            continue
        k, name, key = core.lower(), CORES[core], f"hw.perflevel{n}"
        c.unit(f"{k}_cluster", f"{name} cluster", None, 1, f"The {name.lower()} cores and the L2 cache they share.")
        c.unit(f"{k}_core", f"{name} core", f"{k}_cluster", mac["cores"][core]["count"], "Runs one thread. " + ("Fast and wide; macOS gives it work a person waits for." if core == "P" else "Slower and sparing; macOS gives it background work."))
        c.unit(f"{k}_front", "Fetch and decode", f"{k}_core", 1, "Reads instructions in order, guesses which way branches go, and hands them on.")
        c.unit(f"{k}_window", "Out-of-order window", f"{k}_core", 1, "Holds instructions that wait or are done, until all before them are. It sets how far ahead the core can look.")
        c.unit(f"{k}_int", "Integer units", f"{k}_core", None, "Add, compare, shift, multiply and divide whole numbers.", find="kind:arithmetic")
        c.unit(f"{k}_fp", "Vector units", f"{k}_core", None, "Floating-point and vector arithmetic, 128 bits at a time.", find="kind:float")
        c.unit(f"{k}_ls", "Load and store units", f"{k}_core", None, "Work out addresses and move values between registers and the L1 cache.", find="kind:load")
        c.unit(f"{k}_tlb", "Address caches (TLB)", f"{k}_core", None, "Remember where pages of memory are. A miss has to look it up in page tables.")
        c.unit(f"{k}_l1i", "L1 instruction cache", f"{k}_core", 1, "The instructions used last, next to fetch.")
        c.unit(f"{k}_l1d", "L1 data cache", f"{k}_core", 1, "The data used last, next to the load and store units.")
        c.unit(f"{k}_l2", "L2 cache", f"{k}_cluster", 1, "Shared by the cores of this cluster.")

        clocks = [d["cores"][core]["ghz"] for d in asked.values() if core in d.get("cores", {})]
        if clocks:
            d = next(d["cores"][core] for d in asked.values() if core in d.get("cores", {}))
            c.fact(f"{k}_core", "Clock while measuring", max(clocks), "GHz", "measured", "python3 chips/measure_mac.py", spread=[min(clocks), max(clocks)], note="The highest seen over all questions here; the spread is every question. macOS lowers it when the Mac is warm or busy.", **c.mark(d))
        top, table = highest_clock(core)
        if top:
            c.fact(f"{k}_core", "Highest clock", top, "GHz", "documented", f"ioreg -r -n pmgr -d1 -w0 -l: {table}", note="The last step of the table macOS sets the clock from. Apple's own pages don't state it. With several cores busy, or a warm Mac, it stays lower.")
        else:
            c.unknown(f"{k}_core", "Highest clock", "Apple doesn't state it, and this macOS has no table of clocks for it.")
        if timing:
            c.fact(f"{k}_front", "No-ops handled in a cycle", timing["width"][core], "a cycle", "measured", "python3 explorer.py isa --measure", note="How wide the front of the core is, from two long runs of no-ops. The atlas kept no spread for it.", when=timing["date"], on=timing["chip"])
        if core == "P" and old:
            c.fact("p_front", "Cost of a wrongly guessed branch", round(old["mispredict"], 1), "cycles", "measured", "cpu/isa/tests/costs_apple_m3.json", note="Random against steady branches, from the performance tool's calibration, which kept no spread.", when="2026-12-23", on=old["chip"])
        else:
            c.unknown(f"{k}_front", "Cost of a wrongly guessed branch", "Only measured on performance cores so far.")
        c.unknown(f"{k}_front", "Branches the predictor remembers", "Apple doesn't state it, and it isn't measured yet.")
        c.said(f"{k}_l1i", "Size", f"{key}.l1icachesize")
        note = "Counted between two loads that miss memory: the most that still lets them overlap."
        c.window(f"{k}_window", "No-ops that fit", "nops", core, "no-ops", note + " No-ops may be packed together, so this can be more than the window has places.")
        c.window(f"{k}_window", "Adds that fit", "adds", core, "adds", note + " Each needs a register to write, so this is the window or its integer registers, whichever ends first.")
        c.window(f"{k}_window", "Vector adds that fit", "vectors", core, "vector adds", note + " As for adds, with vector registers.")
        c.window(f"{k}_ls", "Loads that fit in the window", "loads", core, "loads", note + " This is the load queue, if it ends before the window does.")
        c.window(f"{k}_ls", "Stores that fit in the window", "stores", core, "stores", note + " This is the store queue, if it ends before the window does.")
        for key_, title, x in (("nops", "Two loads that miss, with no-ops between", "no-ops"), ("adds", "Two loads that miss, with adds between", "adds")):
            c.curve(f"{k}_window", title, key_, core, x=x)
        if timing:
            engine = cli.atlas()
            instructions(c, f"{k}_int", core, [("Add", "ADDXrs:plain"), ("Add with a shift", "ADDXrs"), ("Multiply", "MADDXrrr"), ("Divide", "SDIVXr")], timing, engine, "arm64")
            instructions(c, f"{k}_fp", core, [("Vector whole-number add", "ADDv4i32"), ("Add", "FADDv4f32"), ("Multiply", "FMULv4f32"), ("Multiply and add", "FMLAv4f32"), ("Divide, 64-bit", "FDIVDrr"), ("Square root, 64-bit", "FSQRTDr"), ("AES round", "AESErr")], timing, engine, "arm64")
            instructions(c, f"{k}_ls", core, [("Load", "LDRXui"), ("Vector load", "LDRQui"), ("Store", "STRXui")], timing, engine, "arm64")
        c.point(f"{k}_ls", "Load that always gives the same value", "guess", core, note="96 loads in a chain, each always finding what it found before. Below the L1 latency, the core guessed the value and went on without waiting.")
        c.point(f"{k}_ls", "A store read back by the next load", "forward", core, note="Both together, when the load waits for a store to the same place.")
        if core == "P" and old:
            for name_, field, note_ in (("Atomic add, alone", "atomic", "No other core uses the line."), ("Atomic add, shared by four cores", "atomic_shared", "Four cores add to one line at once."), ("Lock and unlock, alone", "lock", "A pthread mutex nobody else wants.")):
                c.fact("p_ls", name_, round(old[field], 1), "cycles", "measured", "cpu/isa/tests/costs_apple_m3.json", note=note_ + " From the performance tool's calibration, which kept no spread.", when="2026-12-23", on=old["chip"])
        c.said(f"{k}_l1d", "Size", f"{key}.l1dcachesize")
        c.said(f"{k}_l1d", "Line", "hw.cachelinesize", note="macOS gives one size for the whole chip.")
        c.point(f"{k}_l1d", "Load latency", "load", core, 32768, note="From one load to the next that needs its value, over 32 KB.", level=f"{k}_l1d.latency")
        c.point(f"{k}_l1d", "Read by one core", "read", core, 32768, lambda v: 128 / v, "bytes/cycle", level=f"{k}_l1d.bandwidth")
        c.point(f"{k}_l1d", "Written by one core", "write", core, 32768, lambda v: 128 / v, "bytes/cycle")
        c.unknown(f"{k}_l1d", "Ways", "macOS doesn't report it, and it isn't measured yet.")
        c.said(f"{k}_l2", "Size", f"{key}.l2cachesize")
        c.said(f"{k}_l2", "Cores that share it", f"{key}.cpusperl2", None)
        at = 1 << 20
        c.point(f"{k}_l2", "Load latency", "load", core, at, note="In random order over 1 MB, so a few loads still hit L1.", level=f"{k}_l2.latency")
        c.point(f"{k}_l2", "Read by one core", "read", core, at, lambda v: 128 / v, "bytes/cycle", note="In order over 1 MB.", level=f"{k}_l2.bandwidth")
        c.point(f"{k}_l2", "Written by one core", "write", core, at, lambda v: 128 / v, "bytes/cycle", note="In order over 1 MB.")
        c.unknown(f"{k}_l2", "Ways", "macOS doesn't report it, and it isn't measured yet.")
        c.said(f"{k}_tlb", "Page", "hw.pagesize")
        c.point(f"{k}_tlb", "Load latency over 64 pages", "pages", core, 1 << 20)
        c.point(f"{k}_tlb", "Load latency over 1,024 pages", "pages", core, 1 << 24)
        c.point(f"{k}_tlb", "Load latency over 8,192 pages", "pages", core, 1 << 27, note="Page tables and caches both miss by now.")
        c.window(f"{k}_tlb", "Pages the first level holds", "tlb1", core, "pages", "Where one load in each page first gets slower. The spread is the last size before the step and the first after.", 16384, leaves)
        c.window(f"{k}_tlb", "Pages the second level holds", "tlb2", core, "pages", "The next step, found the same way.", 16384, leaves)
        c.curve(f"{k}_tlb", "Load latency, one place in each 16 KB page", "pages", core)
    c.unit("memory", "Memory", None, 1, "Main memory in the same package, shared by the processor, the GPU and the Neural Engine.")
    c.unit("slc", "System cache", "memory", 1, "A last cache before memory, shared by every part of the chip.")
    c.said("memory", "Size in this Mac", "hw.memsize")
    documented(c, mac["id"])
    for core in mac["cores"]:
        name = CORES[core].lower()
        c.point("memory", f"Load latency from an {name} core" if name[0] == "e" else f"Load latency from a {name} core", "load", core, 1 << 27, note="In random order over 128 MB. It includes looking up the page.", **({"level": "mem.latency"} if core == "P" else {}))
        c.point("memory", f"Read by one {name} core", "read", core, 1 << 27, lambda v: 128 / v, "bytes/cycle", note="In order over 128 MB. Cycles are that core's own.")
        c.point("memory", f"Written by one {name} core", "write", core, 1 << 27, lambda v: 128 / v, "bytes/cycle", note="In order over 128 MB. Cycles are that core's own.")
        c.curve("memory", "Load latency by size, in random order", "load", core)
        c.curve("memory", "Read by one core, by size", "read", core, "bytes/cycle", lambda v: 128 / v)
        c.curve("memory", "Written by one core, by size", "write", core, "bytes/cycle", lambda v: 128 / v)
    if mac["id"] not in PUBLISHED:
        c.unknown("slc", "Size", "Apple doesn't state it, and macOS doesn't report it. Sizes just beyond L2 are a little quicker than memory, but that doesn't give a size.")
    return {"id": mac["id"], "name": mac["name"], "maker": "Apple", "kind": "cpu", "page": "/cpu/", "die": mac["id"].replace("apple_", "die-").replace("_", ""), "isa": "arm64", "about": "Cycles are the core's own, counted by macOS for the thread that ran. Times that other programs could disturb were asked again until they agreed, or left out.",
            "units": c.units, "facts": c.facts, "curves": c.curves}


SPECS = "https://support.apple.com/en-us/118552"
NEWS = "https://www.apple.com/newsroom/2023/10/apple-unveils-m3-m3-pro-and-m3-max-the-most-advanced-chips-for-a-personal-computer/"
FLOP, SLAP, FETCH, ORANGES = "http://yuval.yarom.org/pdfs/KimCGY25.pdf", "https://predictors.fail/files/SLAP.pdf", "https://gofetch.fail/files/gofetch.pdf", "https://arxiv.org/pdf/2502.05317"
IENFLOW = "https://craft.cs.tsinghua.edu.cn/papers/iEnFlow_full.pdf"
# What others published about a chip and nothing here measures: unit, name, value, its unit, page, note. None of it was run on this Mac.
PUBLISHED = {"apple_m3": [
    (None, "Process", "3 nm", None, NEWS, None),
    (None, "Transistors", 25e9, "transistors", NEWS, None),
    ("p_front", "History of jumps the predictor keeps", 120, "jumps", IENFLOW, "By the iEnFlow paper: where they went. A second one holds where the last 28 came from. Measured here with one loop: 112."),
    ("e_front", "History of jumps the predictor keeps", 60, "jumps", IENFLOW, "By the iEnFlow paper: where they went. A second one holds where the last 16 came from. Measured here with one loop: 56."),
    ("p_ls", "Same values before a load's value is guessed", 250, "loads", FLOP, "By the FLOP paper: about, of one instruction. Efficiency cores don't guess."),
    ("p_ls", "Loads whose value it can guess at once", 72, "loads", FLOP, "By the FLOP paper."),
    ("p_ls", "Guesses a load's address", "yes", None, SLAP, "By the SLAP paper: when one load instruction moves on by the same step each time. Efficiency cores don't."),
    ("p_ls", "Prefetcher that follows pointers", "yes", None, FETCH, "By the GoFetch paper: it acts as on the M2. Constant-time mode (DIT) turns it off, which it doesn't on the M1 and M2."),
    ("gpu", "Clock", 1.38, "GHz", ORANGES, "By the paper Apple vs. Oranges."),
    ("gpu", "32-bit operations", 3530, "billion a second", ORANGES, "By the paper Apple vs. Oranges: the most ten cores could do."),
    ("gpu", "Multiplying matrices of 32-bit numbers", 2470, "billion operations a second", ORANGES, "By the paper Apple vs. Oranges, with Apple's own shaders."),
    ("slc", "Size", 8 << 20, "bytes", "https://jia.je/hardware/2024/12/26/apple-m1/", "By Apple's CPU optimization guide, as quoted by Jiajie Chen. macOS doesn't report it. Measured here, sizes just beyond L2 are a little quicker than memory, but that doesn't give a size.")]}
# What should be known about a chip and isn't.
OPEN = {"apple_m3": [
    ("p_front", "Cache of decoded instructions"),
    ("p_front", "Loop buffer"),
    ("p_core", "Writing part of a register"),
    ("p_core", "Denormal numbers"),
    ("p_core", "Clock under heavy vector work"),
    ("p_ls", "Load or store across a line or a page"),
    ("p_ls", "Slowdown with addresses 16 KB apart"),
    ("p_ls", "Misses in flight at once"),
]}
NOBODY = "Not timed here yet, and none of the pages read for this chip gives it."
# Where nothing was measured: what the pages that were read say.
ELSEWHERE_SAID = {("apple_m3", "Vector load, latency"): " No page read gives it for the M3. On an M1's performance core it appears to be 5 cycles, says ocxtal.",
        ("apple_m3", "Store, latency"): " What a store costs shows only when a load reads it back, which stands here as its own fact."}


def documented(c, id):
    """What Apple states, chip by chip. A chip that isn't here has these as not known."""
    c.unit("gpu", "GPU", None, 1, "Draws, and computes through Metal. This explorer doesn't measure it.")
    c.unit("ane", "Neural Engine", None, 1, "Runs neural networks for Core ML. Its instructions aren't public.")
    if id == "apple_m3":
        c.fact("memory", "Read and written by the whole chip", 100, "GB/s", "documented", SPECS, note="The most Apple states for M3.")
        c.fact("ane", "Cores", 16, None, "documented", SPECS)
    else:
        c.unknown("memory", "Read and written by the whole chip", "Not looked up for this chip yet.")
        c.unknown("ane", "Cores", "Not looked up for this chip yet.")
    cores = ask.subprocess.run(["/usr/sbin/ioreg", "-rc", "AGXAccelerator", "-d1"], capture_output=True, text=True).stdout
    m = ask.re.search(r'"gpu-core-count" = (\d+)', cores)
    if m:
        c.fact("gpu", "Cores in this Mac", int(m[1]), None, "documented", "ioreg -rc AGXAccelerator -d1", note="The same chip is sold with fewer.")
    c.unknown("gpu", "Latencies and rates", "Nothing here measures Apple's GPU yet." + (" Philip Turner's metal-benchmarks end with the M2." if id == "apple_m3" else ""))
    c.unknown("ane", "Latencies and rates", "Apple gives no way to time single steps of it." + (" maderix timed whole jobs, on an M4." if id == "apple_m3" else ""))
    for unit, name, value, unit_of, page, note in PUBLISHED.get(id, []):
        c.fact(unit, name, value, unit_of, "documented", page, note=note)
    for unit, name in OPEN.get(id, []):
        c.unknown(unit, name, NOBODY)


def pieces(q, core):
    """A question cut into parts of a few points each, so that one busy minute loses little: (the whole, [the parts])."""
    q = {**q, "sweep": cli.swept(q.get("sweep")), "cores": core}
    whole = ask.question(**q)
    if not whole["sweep"]:
        return whole, [q]
    name, xs = whole["sweep"]["name"], whole["sweep"]["values"]
    cut = [xs[i:i + PIECE] for i in range(0, len(xs), PIECE)]
    return whole, [{**q, name: part} if name in ("size", "step") else {**q, "sweep": {"name": name, "values": part}} for part in cut]


def measure(mac, asked, keep, turn, first):
    """Ask what has no answer yet, a part at a time, those asked least often first. In a turn only one part is asked. Returns how many are left, and whether any was asked."""
    todo = []
    for n, key in enumerate(sorted(QUESTIONS, key=lambda k: k not in first)):
        for core in mac["cores"]:                                           # each kind of core apart: one that is too busy doesn't lose the other
            d = asked.setdefault(key, {"cores": {}, "parts": {}})
            if core in d["cores"] and not d["cores"][core].get("missing"):
                continue
            whole, parts = pieces(QUESTIONS[key], core)
            got, tries = d.setdefault("parts", {}).setdefault(core, {}), d.setdefault("tries", {}).setdefault(core, {})
            todo += [(key not in first, tries.get(str(i), 0), n, key, core, i, len(parts), part, whole) for i, part in enumerate(parts) if str(i) not in got]
    todo.sort(key=lambda t: t[:3])
    left = len(todo)
    for _, _, _, key, core, i, of, part, whole in todo[:1] if turn else todo:
        d = asked[key]
        got, tries = d["parts"][core], d["tries"][core]
        tries[str(i)] = tries.get(str(i), 0) + 1
        try:
            x = ask.ask(**part, patience=60)
            got[str(i)] = {**x["cores"][core], **{k: x[k] for k in ("when", "chip", "busy")}}
            said, left = f"others kept {x['busy']:.0%} of the cores busy", left - 1
        except ask.Refused as err:
            said = str(err)
            d.setdefault("refused", {})[core] = "This Mac was too busy to trust an answer." if "too busy" in said or "over four minutes" in said else said
        print(f"{key} on {core}, part {i + 1} of {of}: {said}", flush=True)
        if len(got) * 2 > of:                                               # most of it is enough: what is missing is left out
            have = [got[k] for k in sorted(got, key=int)]
            d["cores"][core] = {"points": [p for x in have for p in x["points"]], "ghz": max(x["ghz"] for x in have), "busy": max(x["busy"] for x in have), "when": max(x["when"] for x in have),
                                "chip": have[0]["chip"], "missing": of - len(got), "again": ask.again(whole)}
        keep()
    return left, bool(todo)


def main():
    mac = ask.here() or sys.exit("This writes the file for a Mac with Apple silicon, and this isn't one.")
    kept = HOME / f"asked-{mac['id']}.json"
    asked = json.loads(kept.read_text()) if kept.exists() and "--again" not in sys.argv else {}

    def keep():
        HOME.mkdir(parents=True, exist_ok=True)
        kept.write_text(json.dumps(asked))
    if "--again" in sys.argv and "--turn" in sys.argv:
        sys.exit(f"--again forgets every answer, so each turn would start over. To begin afresh in turns, move {kept} away first.")
    first = sys.argv[sys.argv.index("--first") + 1].split(",") if "--first" in sys.argv else []
    left, any_ = (0, True) if "--write" in sys.argv else measure(mac, asked, keep, "--turn" in sys.argv, first)
    doc = elsewhere.several(elsewhere.fill(make(asked)))
    out = ROOT / f"chips/{mac['id']}.json"
    one = lambda rows: "[\n" + ",\n".join("  " + json.dumps(r, ensure_ascii=False) for r in rows) + "\n ]"  # noqa: E731
    head = {k: v for k, v in doc.items() if k not in ("units", "facts", "curves")}
    was = json.loads(out.read_text(encoding="utf-8")) if out.exists() else {}
    others = {k: was[k] for k in ("notes", "start", "memory", "cores", "pipeline", "work") if k in was}             # not from here, so left as they are
    if others:
        head.update({k: v for k, v in others.items() if not isinstance(v, list)})
    out.write_text(json.dumps(head, ensure_ascii=False, indent=1)[:-2] + "".join(f',\n "{k}": {one(v)}' for k, v in {**{k: doc[k] for k in ("units", "facts", "curves")}, **others}.items() if isinstance(v, list)) + "\n}\n", encoding="utf-8")      # a line a fact, so that a diff can be read
    print(f"Wrote {out.relative_to(ROOT)}." + (f" {left} parts are left; run it again for those." if left else ""))
    return 0 if any_ else 1


if __name__ == "__main__":
    raise SystemExit(main())
