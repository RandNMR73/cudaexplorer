"""Writes chips/ID.json for the Apple chip in this Mac: what macOS says about it, what ask.py measures on it, and the instruction times the atlas kept.

    python3 chips/measure_mac.py            measure what isn't measured yet, then write the file. 5 to 15 minutes; best while the Mac is idle
    python3 chips/measure_mac.py --again    measure everything afresh
    python3 chips/measure_mac.py --write    only write the file, from what was measured before

Every answer is kept beside the explorer's other files. A question this Mac was too busy for becomes a fact that isn't known, with that as its reason.
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import cli  # noqa: E402

ask, ROOT = cli.ask, Path(__file__).resolve().parents[1]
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
    "read": {"code": READ, "size": POWERS},
    "write": {"code": READ.replace("ldp", "stp"), "size": POWERS},
    "forward": {"code": "str x4, [x1]\nldr x4, [x1]"},
    "nops": between("nop", "n=100..3000:100"),
    "adds": between("add x5, x6, x7", "n=60..780:20"),
    "vectors": between("fadd v5.4s, v6.4s, v7.4s", "n=60..780:20"),
    "loads": between("ldr x5, [x1]", "n=20..400:10"),
    "stores": between("str x5, [x1, #8]", "n=10..200:5"),
}


def step(points):
    """Where a curve climbs from its low end to its high one: (the middle, the last clearly low point, the first clearly high one), or None when there is no such step."""
    ys = [p["cycles"] for p in points]
    low, high = min(ys[:3]), sorted(ys)[-3]
    if high < 1.4 * low:
        return None
    a = [p["x"] for p in points if p["cycles"] <= low + .3 * (high - low)]
    b = [p["x"] for p in points if p["cycles"] >= low + .7 * (high - low)]
    if not a or not b or max(a) >= min(b) and max(a) - min(b) > .15 * max(a):
        return None
    lo, hi = min(max(a), min(b)), max(max(a), min(b))
    return round((lo + hi) / 2), lo, hi


class Chip:
    def __init__(self, mac, asked):
        self.mac, self.asked, self.units, self.facts, self.curves = mac, asked, [], [], []

    def unit(self, id, name, parent, count, about, **more):
        self.units.append({"id": id, "name": name, "parent": parent, "count": count, "about": about, **more})

    def fact(self, unit, name, value, unit_of, kind, source, **more):
        self.facts.append({"unit": unit, "name": name, "value": value, **({"unit_of": unit_of} if unit_of else {}), "kind": kind, "source": source, **{k: v for k, v in more.items() if v not in (None, "", [])}})

    def said(self, unit, name, key, unit_of="bytes", note=None):
        self.fact(unit, name, int(ask.sysctl(key, "0")), unit_of, "documented", f"sysctl {key}", note=note)

    def unknown(self, unit, name, why, source="nothing found"):
        self.fact(unit, name, None, None, "unknown", source, note=why)

    def got(self, key, core):
        d = self.asked.get(key, {})
        return d.get("cores", {}).get(core), d

    def mark(self, d):
        return {"when": d["when"], "on": d["chip"]}

    def point(self, unit, name, key, core, x=None, per=None, unit_of="cycles", note=None, **more):
        """One point of an answer as a fact. per(cycles) turns cycles into something else, such as bytes a cycle."""
        g, d = self.got(key, core)
        if not g:
            return self.unknown(unit, name, d.get("refused") or "Not measured yet.", "python3 chips/measure_mac.py")
        p = next(p for p in g["points"] if p["x"] == x)
        if not p["steady"]:
            return self.unknown(unit, name, "It didn't hold still while it was measured.", d["again"])
        f = per or (lambda c: c)
        low, high = sorted((f(p["low"]), f(p["high"])))
        return self.fact(unit, name, round(f(p["cycles"]), 3), unit_of, "measured", d["again"], spread=[round(low, 3), round(high, 3)], note=note, **self.mark(d), **more)

    def curve(self, unit, name, key, core, y="cycles", per=None, x="bytes", note=None):
        g, d = self.got(key, core)
        pts = [[p["x"], round((per or (lambda c: c))(p["cycles"]), 3)] for p in g["points"] if p["steady"]] if g else []
        if len(pts) > 1:
            left = len(g["points"]) - len(pts)
            note = " ".join(x for x in (note, f"{left} points that didn't hold still are left out." if left else "") if x)
            self.curves.append({"unit": unit, "name": name, "series": CORES[core] + " core", "x": x, "y": y, "points": pts, "kind": "measured", "source": d["again"], **self.mark(d), **({"note": note} if note else {})})

    def window(self, unit, name, key, core, what, note):
        g, d = self.got(key, core)
        if not g:
            return self.unknown(unit, name, d.get("refused") or "Not measured yet.", "python3 chips/measure_mac.py")
        at = step([p for p in g["points"] if p["steady"]] or g["points"])
        if not at:
            return self.unknown(unit, name, f"No clear step up to {g['points'][-1]['x']} {what}.", d["again"])
        return self.fact(unit, name, at[0], what, "measured", d["again"], spread=[at[1], at[2]], note=note, **self.mark(d))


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
                c.unknown(unit, what, "Its time didn't settle, or it writes nothing another instruction can wait for.", source)
                continue
            ends = sorted((turn(got[0]), turn(got[0] * (1 + got[1]))))
            c.fact(unit, what, round(turn(got[0]), 3), unit_of, "measured", source, spread=[round(min(ends[0], round(turn(got[0]), 3)), 3), round(max(ends[1], round(turn(got[0]), 3)), 3)], note="The best sample; the spread goes to the middle one.", **where, **link)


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
            d = next(d for d in asked.values() if core in d.get("cores", {}))
            c.fact(f"{k}_core", "Clock while measuring", max(clocks), "GHz", "measured", "python3 chips/measure_mac.py", spread=[min(clocks), max(clocks)], note="The highest seen over all questions here; the spread is every question. macOS lowers it when the Mac is warm or busy.", **c.mark(d))
        c.unknown(f"{k}_core", "Highest clock", "Apple doesn't state it, and macOS doesn't report it.")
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
        c.point(f"{k}_ls", "A store read back by the next load", "forward", core, note="Both together, when the load waits for a store to the same place.")
        if core == "P" and old:
            for name_, field, note_ in (("Atomic add, alone", "atomic", "No other core uses the line."), ("Atomic add, shared by four cores", "atomic_shared", "Four cores add to one line at once."), ("Lock and unlock, alone", "lock", "A pthread mutex nobody else wants.")):
                c.fact("p_ls", name_, round(old[field], 1), "cycles", "measured", "cpu/isa/tests/costs_apple_m3.json", note=note_ + " From the performance tool's calibration, which kept no spread.", when="2026-12-23", on=old["chip"])
        c.said(f"{k}_l1d", "Size", f"{key}.l1dcachesize")
        c.said(f"{k}_l1d", "Line", "hw.cachelinesize", note="macOS gives one size for the whole chip.")
        c.point(f"{k}_l1d", "Load latency", "load", core, 32768, note="From one load to the next that needs its value, over 32 KB.")
        c.point(f"{k}_l1d", "Read by one core", "read", core, 32768, lambda v: 128 / v, "bytes/cycle")
        c.point(f"{k}_l1d", "Written by one core", "write", core, 32768, lambda v: 128 / v, "bytes/cycle")
        c.unknown(f"{k}_l1d", "Ways", "macOS doesn't report it, and it isn't measured yet.")
        c.said(f"{k}_l2", "Size", f"{key}.l2cachesize")
        c.said(f"{k}_l2", "Cores that share it", f"{key}.cpusperl2", None)
        at = 1 << 20
        c.point(f"{k}_l2", "Load latency", "load", core, at, note="In random order over 1 MB, so a few loads still hit L1.")
        c.point(f"{k}_l2", "Read by one core", "read", core, at, lambda v: 128 / v, "bytes/cycle", note="In order over 1 MB.")
        c.point(f"{k}_l2", "Written by one core", "write", core, at, lambda v: 128 / v, "bytes/cycle", note="In order over 1 MB.")
        c.unknown(f"{k}_l2", "Ways", "macOS doesn't report it, and it isn't measured yet.")
        c.said(f"{k}_tlb", "Page", "hw.pagesize")
        c.point(f"{k}_tlb", "Load latency over 64 pages", "pages", core, 1 << 20)
        c.point(f"{k}_tlb", "Load latency over 1,024 pages", "pages", core, 1 << 24)
        c.point(f"{k}_tlb", "Load latency over 8,192 pages", "pages", core, 1 << 27, note="Page tables and caches both miss by now.")
        c.unknown(f"{k}_tlb", "Pages each level holds", "The steps of the curve say about how many, but not how many exactly.")
        c.curve(f"{k}_tlb", "Load latency, one place in each 16 KB page", "pages", core)
    c.unit("memory", "Memory", None, 1, "Main memory in the same package, shared by the processor, the GPU and the Neural Engine.")
    c.unit("slc", "System cache", "memory", 1, "A last cache before memory, shared by every part of the chip.")
    c.said("memory", "Size in this Mac", "hw.memsize")
    documented(c, mac["id"])
    for core in mac["cores"]:
        name = CORES[core].lower()
        c.point("memory", f"Load latency from a {name} core", "load", core, 1 << 27, note="In random order over 128 MB. It includes looking up the page.")
        c.point("memory", f"Read by one {name} core", "read", core, 1 << 27, lambda v: 128 / v, "bytes/cycle", note="In order over 128 MB. Cycles are that core's own.")
        c.point("memory", f"Written by one {name} core", "write", core, 1 << 27, lambda v: 128 / v, "bytes/cycle", note="In order over 128 MB. Cycles are that core's own.")
        c.curve("memory", "Load latency by size, in random order", "load", core)
        c.curve("memory", "Read by one core, by size", "read", core, "bytes/cycle", lambda v: 128 / v)
        c.curve("memory", "Written by one core, by size", "write", core, "bytes/cycle", lambda v: 128 / v)
    c.unknown("slc", "Size", "Apple doesn't state it, and macOS doesn't report it. Sizes just beyond L2 are a little quicker than memory, but that doesn't give a size.")
    return {"id": mac["id"], "name": mac["name"], "maker": "Apple", "kind": "cpu", "page": "/cpu/", "isa": "arm64", "about": "Cycles are the core's own, counted by macOS for the thread that ran. Times that other programs could disturb were asked again until they agreed, or left out.",
            "units": c.units, "facts": c.facts, "curves": c.curves}


SPECS = "https://support.apple.com/en-us/118552"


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
    c.unknown("gpu", "Latencies and rates", "Nothing here measures Apple's GPU yet.")
    c.unknown("ane", "Latencies and rates", "Apple gives no way to time single steps of it.")


def main():
    mac = ask.here() or sys.exit("This writes the file for a Mac with Apple silicon, and this isn't one.")
    kept = HOME / f"asked-{mac['id']}.json"
    asked = json.loads(kept.read_text()) if kept.exists() and "--again" not in sys.argv else {}
    if "--write" not in sys.argv:
        for key, q in QUESTIONS.items():
            for core in mac["cores"]:                                       # each kind of core apart: one that is too busy doesn't lose the other
                if core in asked.get(key, {}).get("cores", {}):
                    continue
                d = asked.setdefault(key, {})
                try:
                    got = ask.ask(**{**q, "sweep": cli.swept(q.get("sweep")), "cores": core, "wait": 150})
                    d.update({k: v for k, v in got.items() if k in ("when", "chip", "again")}, cores={**d.get("cores", {}), **got["cores"]})
                    d.pop("refused", None)
                    said = f"busy {got['busy']:.0%}" + "".join("; " + w for w in got["warnings"])
                except ask.Refused as err:
                    d["refused"] = said = "This Mac was too busy to trust an answer." if "too busy" in str(err) else str(err)
                    said = str(err)
                print(f"{key} on {core}: {said}", flush=True)
                HOME.mkdir(parents=True, exist_ok=True)
                kept.write_text(json.dumps(asked))
    doc = make(asked)
    out = ROOT / f"chips/{mac['id']}.json"
    one = lambda rows: "[\n" + ",\n".join("  " + json.dumps(r, ensure_ascii=False) for r in rows) + "\n ]"  # noqa: E731
    head = {k: v for k, v in doc.items() if k not in ("units", "facts", "curves")}
    out.write_text(json.dumps(head, ensure_ascii=False, indent=1)[:-2] + "".join(f',\n "{k}": {one(doc[k])}' for k in ("units", "facts", "curves")) + "\n}\n", encoding="utf-8")      # a line a fact, so that a diff can be read
    print(f"Wrote {out.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
