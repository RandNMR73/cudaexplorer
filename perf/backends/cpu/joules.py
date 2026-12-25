"""What each kind of work costs this chip's performance cores in energy. joules.c runs small loops and reads macOS's own count for the thread, in
nanojoules; the loops' machine code says what is in them, and a fit turns that into a price for each kind. Two sets of loops are held back from
the fit: h_ helped to choose what has a price, and x_ was looked at only when that was settled, so the error that is published is that of x_.

    python3 perf/backends/cpu/joules.py --measure [SECONDS] [--raw FILE] [--keep]     measure here, fit, test and print the prices; --keep uses them from now on
    python3 perf/backends/cpu/joules.py --memory [SECONDS]                   what a line from memory costs outside the cores, from macOS's counts for the whole Mac
    python3 perf/backends/cpu/joules.py --fit FILE...                        fit again from kept measurements, one file for each sitting

A sitting whose yardstick is out of step with the others', or with the prices this chip has, is refused: every price rests on that one loop.
"""
from __future__ import annotations

import json
import math
import re
import statistics
import subprocess
import sys
import tempfile
import time
from collections import Counter, defaultdict
from functools import lru_cache
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path[:0] = [p for p in (str(HERE), str(HERE.parents[1])) if p not in sys.path]
import collect  # noqa: E402
import costs as chipcosts  # noqa: E402
import pipeline  # noqa: E402

VERSION = 3
APART = 0.1                         # how far all loops together may be from what they were in the other sittings, held against the yardstick, before a sitting is refused
MODES = 0.15                        # at 2.17 GHz in Low Power Mode, five functions cost 5 to 14% less than the curve says, which is measured while the clock is on its way up
STEP = 0.05                          # clocks further apart than this part are another clock
ORDINARY = 3                        # how much more an ordinary loop (t_) counts in the fit than one that does a single thing: they are what gets explained
TICK = 1e9 / 24e6                   # ns
SAY = {"cycle": "a cycle, whatever is done in it", "inst": "handing on one instruction", "int": "whole-number arithmetic", "imul": "a whole-number multiply", "sdiv": "a whole-number division",
       "fp": "arithmetic on one real number", "fpa": "a multiply and add of one real number", "vfp": "arithmetic on a vector of real numbers", "vfpa": "a multiply and add of vectors", "vint": "arithmetic on a vector of whole numbers", "fdiv": "a division or root of real numbers",
       "load": "a load that hits the first cache", "load16": "each 16 bytes it loads", "chain": "a load at the address the last one brought", "store": "a store", "store16": "each 16 bytes it stores", "branch": "a branch", "atomic": "an atomic update",
       "guess": "a wrong guess at a branch", "wait": "a cycle more while a line is on its way", "l2": "a 128-byte line from the second cache", "memory": "a 128-byte line from memory, without the memory's own energy"}
# what the loops do besides their instructions, for each turn of the loop: counted by how they are made
EVENTS = {"e_guess": {"guess": 0.5}, "chase_1M": {"l2": 0.875}, "chase_64M": {"memory": 1}, "read_4M": {"l2": 1}, "read_128M": {"memory": 1}, "write_4M": {"l2": 1}, "write_128M": {"memory": 1},
          "h_above": {"guess": 2048}, "t_choice": {"guess": 2048}, "x_sign": {"guess": 2048}, "chase_2M": {"l2": 0.94}, "chase_32M": {"memory": 0.75, "l2": 0.25}, "read_2M": {"l2": 1}, "read_64M": {"memory": 1}}
CODE = {**{f"chase_{n}": "chase" for n in ("64K", "1M", "2M", "32M", "64M")}, **{f"{k}_{n}": f"stream_{k}" for k in ("read", "write") for n in ("64K", "2M", "4M", "64M", "128M")}, "atomic": "bump_atomic"}
RAMP = ("t_sum_doubles", "x_adler", "t_table", "x_clip", "t_fir", "x_variance", "t_scatter", "x_two_tables", "t_random", "x_sign", "t_bytes")      # each at many clocks
HELD = ("h_", "x_", "chase_2M", "chase_32M", "read_2M", "read_64M")


def held(name) -> bool:
    return name.startswith(HELD)


def kinds(op) -> Counter:
    """What one instruction is made of, in the names of the prices."""
    if op.kind == "none":
        return Counter(inst=1)
    if op.kind in ("load", "store"):
        return Counter({"inst": 1, op.kind: 1, op.kind + "16": pipeline.moved(op) / 16})
    if op.kind == "fp":
        wide = "x" in op.data
        both = "a" * (op.lat == "fma")
        return Counter({"inst": 1, "vint" if op.data.startswith("i") and wide or not op.data else "vfp" + both if wide else "fp" + both: 1})
    return Counter({"inst": 1, op.kind if op.kind in ("imul", "sdiv", "fdiv", "branch", "atomic") else "int": 1})


def mixed(r) -> Counter:
    """The same for a loop. A load whose address is what the same load brought the turn before is a `chain`: it costs more than others, perhaps for the guesses this core makes ahead of it."""
    out = Counter()
    for o in r.ops:
        out.update(kinds(o))
        out["chain"] += o.kind == "load" and chained(o, r)
    return +out


def chained(load, r) -> bool:
    known = set(load.defs)
    for o in r.ops[r.ops.index(load) + 1:] + r.ops[:r.ops.index(load)]:
        known = known | set(o.defs) if set(o.uses) & known else known - set(o.defs)
    return bool(set(pipeline._regs(load.mem)) & known)


# --- measuring ---

def rows(text) -> list:
    """The measured loops, each with the yardstick's nJ a cycle just before and after it. Only what ran on performance cores counts."""
    got, line = [], [x.split() for x in text.splitlines() if x[:1] in "PABCD" and len(x.split()) == 12]
    rate = lambda r: int(r[8]) / int(r[5]) if int(r[5]) > 1e6 else None  # noqa: E731
    for i in range(1, len(line) - 1):
        r, near = line[i], [rate(line[k]) for k in (i - 1, i + 1) if line[k][1] == "ref"]
        near = [x for x in near if x]
        ins, cyc, nj, ticks = int(r[4]), int(r[5]), int(r[8]), int(r[10])
        if r[1] == "ref" or not near or cyc < 2e6 or ins < 0.5 * (ins + int(r[6])):
            continue
        turns = int(r[3]) * ins / (ins + int(r[6]))
        got.append({"name": r[1], "ins": ins / turns, "cycles": cyc / turns, "nj": nj / turns, "ref": statistics.mean(near), "hz": cyc / (ticks * TICK) * 1e9})
    return got


def measure(seconds=50) -> str:
    """The raw lines of as many rounds as fit in the time."""
    out, end = [], time.time() + seconds
    with tempfile.TemporaryDirectory(prefix="perf-joules-") as tmp:
        exe = build(tmp)
        while time.time() < end - 0.25 * seconds or not out:
            out.append(subprocess.run([str(exe), "14", "all"], capture_output=True, text=True, timeout=120).stdout)
        out += ramp(exe, end)
    return "".join(out)


def ramp(exe, end) -> list:
    """Ordinary loops in short bursts after a rest: the clock is then still on its way up, so they are seen at the lower ones too."""
    out = []
    while time.time() < end:
        i = len(out)
        time.sleep((0.005, 0.03, 0.1)[i % 3])
        out.append(subprocess.run([str(exe), ("0.5", "1", "2", "4")[i // len(RAMP) % 4], RAMP[i % len(RAMP)]], capture_output=True, text=True, timeout=60).stdout)
    return out


def build(tmp) -> Path:
    exe = Path(tmp) / "joules"
    subprocess.run(["/usr/bin/clang", "-O2", "-w", str(HERE / "joules.c"), "-o", str(exe)], check=True, capture_output=True, timeout=60)
    return exe


@lru_cache(1)
def contents() -> dict:
    """The part of each loop that repeats, as a mix for one instruction."""
    with tempfile.TemporaryDirectory(prefix="perf-joules-") as tmp:
        code = pipeline.disassemble(build(tmp))
    out = {}
    for name in [n for n in code if n.startswith(("e_", "t_", "h_", "x_"))] + list(CODE):
        f = next((k for k in code if re.fullmatch(re.escape(CODE.get(name, name)) + r"(\.\d+)?", k)), None)
        loops = [r for r in pipeline.regions(f, code[f]) if r.loop and r.inner] if f else []
        if loops:
            best = max(loops, key=lambda r: r.lo)          # what comes before it only makes the data
            n = len(best.ops)
            out[name] = {k: v / n for k, v in mixed(best).items()}
    return out


# --- sittings ---

class Refused(Exception):
    """This measurement can't be trusted. The text says why."""


def units(text) -> dict:
    """{loop: its energy an instruction, in the yardstick's}: what a sitting says, whatever the clock was."""
    at = defaultdict(list)
    for r in rows(text):
        at[r["name"]].append(r["nj"] / r["ref"] / r["ins"])
    return {k: statistics.median(v) for k, v in at.items() if len(v) >= 3}


def agree(each, known=None) -> float | None:
    """How far a loop is from itself, from one sitting to the next, on average; None with one sitting and nothing known. A yardstick that reads low makes
    every other loop look dear by the same factor, and nothing inside its own sitting shows it. So `each` is held against the middle of all, or against `known`."""
    if len(each) < 2 and not known:
        return None
    middle = known or {k: statistics.median(e[k] for e in each if k in e) for k in set().union(*each)}
    ratios = [{k: v / middle[k] for k, v in e.items() if middle.get(k)} for e in each]
    if any(len(x) < 5 for x in ratios):
        raise Refused("A sitting has under five loops in common with the others, too few to check its yardstick.")
    step = [statistics.median(x.values()) for x in ratios]
    if max(step) / min(step) - 1 > APART or known and max(abs(s - 1) for s in step) > APART:
        raise Refused("The sittings don't agree, so none of this is used. Held against the yardstick loop, all other loops together cost " + ", ".join(f"{s:.2f}x" for s in step)
                      + f" what they cost {'when this chip was last measured' if known else 'in the middle of the sittings'}. The yardstick then read too low where that is above 1, or too high where it is below. "
                      "Other compilers, macOS versions and a busy Mac can do that. Measure again, and leave out the sitting that stands apart.")
    return statistics.mean(abs(v - 1) for x in ratios for v in x.values())


def by_clock(texts) -> tuple:
    """([[GHz, the yardstick's nJ a cycle, how often]], how far off that is): a faster clock needs a higher voltage, so the same work costs more, and near the
    top much more. The shape comes from all loops that stay near the core, each held against itself. The error is of the x_ loops, which the shape
    never saw, and only clocks at which those ran are kept: taken from another clock to the usual one, nine in ten of their readings came nearer than that to
    what the loop costs there. None when they were hardly seen at another clock."""
    at, own = defaultdict(list), defaultdict(list)
    for i, text in enumerate(texts):
        for r in (x.split() for x in text.splitlines() if x[:1] in "PABCD" and len(x.split()) == 12):
            ins, cyc, nj, ticks = int(r[4]), int(r[5]), int(r[8]), int(r[10])
            if cyc > 3e5 and ins > 0.95 * (ins + int(r[6])) and nj and not re.search(r"_\d+M$", r[1]):
                at[r[1], round(cyc / (ticks * TICK) * 10) / 10, i].append(nj / (int(r[3]) * ins / (ins + int(r[6]))))
                if r[1] == "ref":
                    own[round(cyc / (ticks * TICK) * 10) / 10].append(nj / cyc)
    cells = {k: (math.log(statistics.median(v)), len(v)) for k, v in at.items() if len(v) >= 3}
    learn = {k: v for k, v in cells.items() if k[0][:2] != "x_"}
    if not own or not learn:
        return [], None
    top = max(own, key=lambda b: len(own[b]))
    shape, work = defaultdict(float), {}
    for _ in range(200):
        for name in {k[0] for k in learn}:
            work[name] = statistics.mean(v - shape[b] for (n, b, _), (v, _) in learn.items() if n == name)
        for b in {k[1] for k in learn}:
            shape[b] = statistics.mean(v - work[n] for (n, c, _), (v, _) in learn.items() if c == b)
    tried = {k[1] for k in cells if k[0][:2] == "x_"}
    level = statistics.median(own[top])
    clock = [[b, round(level * math.exp(shape[b] - shape[top]), 4), sum(v[1] for k, v in learn.items() if k[1] == b)] for b in sorted({k[1] for k in learn}) if not tried or min(tried) <= b <= max(tried)]
    far = []
    for name in {k[0] for k in cells if k[0][:2] == "x_"}:
        mine = [(b, v - shape[b]) for (n, b, _), (v, _) in cells.items() if n == name and b in {k[1] for k in learn}]
        here = [v for b, v in mine if abs(b / top - 1) <= STEP]
        far += [abs(math.exp(v - statistics.median(here)) - 1) for b, v in mine if here and abs(b / top - 1) > STEP]
    return clock, sorted(far)[int(0.9 * len(far))] if len(far) >= 5 else None


# --- fitting ---

def fit(got, mix, clock=(), between=None, apart=None) -> dict:
    """Prices that are never negative and miss the loops by the least, in parts of each loop's energy. In units of the yardstick's energy a cycle, so
    that the clock and voltage of the moment cancel; `ref` turns them into nJ."""
    seen = defaultdict(list)
    for r in got:
        seen[r["name"]].append(r)
    points = {}
    for name, rs in seen.items():
        if name not in mix or len(rs) < 3:
            continue
        y = [r["nj"] / r["ref"] / r["ins"] for r in rs]
        ins, cyc = (statistics.median(r[k] for r in rs) for k in ("ins", "cycles"))
        x = Counter(mix[name], cycle=cyc / ins)
        x.update({k: v / ins for k, v in EVENTS.get(name, {}).items()})
        near = seen.get(re.sub(r"_\d+M$", "_64K", name))
        if near and near is not rs:                 # the same loop with its data at hand says how long it waited for lines
            x["wait"] = max(0.0, cyc - statistics.median(r["cycles"] for r in near)) / ins
        q = statistics.quantiles(y, n=4)
        points[name] = {"x": dict(x), "y": statistics.median(y), "spread": (q[2] - q[0]) / 2 / statistics.median(y), "n": len(y)}
    learn = {k: p for k, p in points.items() if not held(k)}
    names = [n for n in SAY if any(n in p["x"] for p in learn.values())]
    price = dict.fromkeys(names, 0.1)
    weight = [ORDINARY if k.startswith("t_") else 1 for k in learn]
    rows_ = [[w * p["x"].get(n, 0) / p["y"] for n in names] for w, p in zip(weight, learn.values())]
    left = [w - sum(a * price[n] for a, n in zip(r, names)) for w, r in zip(weight, rows_)]
    for _ in range(20000):                          # one price at a time, each to where the squares are least
        for i, n in enumerate(names):
            down = sum(r[i] ** 2 for r in rows_)
            if down:
                new = max(0.0, price[n] + sum(r[i] * e for r, e in zip(rows_, left)) / down)
                if new != price[n]:
                    left = [e - r[i] * (new - price[n]) for r, e in zip(rows_, left)]
                    price[n] = new
    off = {k: sum(v * price.get(n, 0) for n, v in p["x"].items()) / p["y"] - 1 for k, p in points.items()}
    learnt, seen_, tested = ([abs(v) for k, v in off.items() if test(k)] for test in (lambda k: not held(k), lambda k: held(k) and k[:2] != "x_", lambda k: k[:2] == "x_"))
    return {"version": VERSION, "chip": chipcosts.chip()["name"], "macos": chipcosts.chip()["os"], "price": {k: round(v, 5) for k, v in price.items()}, "ref": statistics.median(r["ref"] for r in got),
            "hz": statistics.median(r["hz"] for r in got), "clock": list(clock), "seen": {k: round(p["y"], 4) for k, p in points.items()}, "fitted_on": len(learnt), "tested_on": len(tested),
            "error": {"fitted": statistics.mean(learnt), "held": statistics.mean(tested) if tested else None, "held_most": max(tested, default=None), "chosen": statistics.mean(seen_) if seen_ else None,
                      "between": between, "clock": apart},
            "off": {k: round(v, 3) for k, v in off.items()}, "spread": {k: round(p["spread"], 3) for k, p in points.items()}}


def memory(seconds=40) -> dict:
    """nJ that the memory and the way to it take for each 128-byte line, as macOS counts for the whole Mac: a loop that streams from memory in turns with one that stays in the first
    cache, so that what other programs use falls out as far as it stays the same."""
    import ioreport
    names, got, base, end = ("DRAM", "AMCC", "DCS"), {}, [], time.time() + seconds
    with tempfile.TemporaryDirectory(prefix="perf-joules-") as tmp, ioreport.Reader(("Energy Model",)) as r:
        exe = build(tmp)

        def once(name):
            a, begun = r.read(), time.time()
            out = subprocess.run([str(exe), "250", name], capture_output=True, text=True, timeout=60).stdout
            took, d = time.time() - begun, ioreport.since(a, r.read())
            lines = sum(int(x.split()[3]) for x in out.splitlines() if x.split()[1:2] == [name])
            return {n: next((v["joules"] for k, v in d.items() if k[2] == n and "joules" in v), None) for n in names}, took, lines
        while time.time() < end:
            for name in ("read_128M", "write_128M"):
                (idle, t0, _), (used, t1, lines) = once("read_64K"), once(name)
                for n in names:
                    if idle[n] is not None and used[n] is not None and lines:
                        got.setdefault((name.split("_")[0], n), []).append((used[n] - idle[n] / t0 * t1) / lines * 1e9)
    out = {}
    for (how, n), v in got.items():
        q = statistics.quantiles(v, n=4) if len(v) > 3 else [min(v), 0, max(v)]
        out.setdefault(how, {})[n] = {"nj": round(statistics.median(v), 2), "low": round(q[0], 2), "high": round(q[2], 2), "turns": len(v)}
    return out


@lru_cache(1)
def prices():
    """This chip's prices: measured here before, or shipped with the tool for a chip it was measured on. None when there are none."""
    slug = re.sub(r"\W+", "_", chipcosts.chip()["name"].lower())
    for f in (collect.CACHE.parent / f"joules-{slug}.json", HERE / f"costs/{slug}_energy.json"):
        if f.exists():
            got = json.loads(f.read_text())
            if got.get("version") == VERSION:
                return got
    return None


def off(p) -> float:
    """How far a share can be off: what the held-back loops say, and how far one sitting is from the next. Where that isn't known, as far as a sitting may be."""
    between = p["error"].get("between")
    return (p["error"]["held"] ** 2 + (APART if between is None else between) ** 2) ** 0.5


def yardstick(p, hz) -> float:
    """nJ for one unit of price at a clock, between the clocks it was seen at. Outside them it stays at the nearest one's."""
    rows_ = p["clock"] or [[p["hz"] / 1e9, p["ref"], 1]]
    ghz = min(max(hz / 1e9, rows_[0][0]), rows_[-1][0])
    for (a, x, _), (b, y, _) in zip(rows_, rows_[1:]):
        if ghz <= b:
            return x + (y - x) * (ghz - a) / (b - a)
    return rows_[-1][1]


def main(argv) -> int:
    known = None
    if argv[:1] == ["--fit"]:
        texts = [Path(f).read_text() for f in argv[1:] if f[0] != "-"]
    elif argv[:1] == ["--measure"]:
        texts = [measure(float(argv[1]) if len(argv) > 1 and argv[1][0] != "-" else 50)]
        if "--raw" in argv:
            Path(argv[argv.index("--raw") + 1]).write_text(texts[0])
        known = (prices() or {}).get("seen")
    elif argv[:1] == ["--memory"]:
        print(json.dumps(memory(float(argv[1]) if len(argv) > 1 else 40), indent=1))
        return 0
    else:
        print(__doc__)
        return 2
    try:
        between = agree([units(t) for t in texts], known)
    except Refused as err:
        print(err, file=sys.stderr)
        return 1
    clock, apart = by_clock(texts)
    said = json.dumps(fit([r for t in texts for r in rows(t)], contents(), clock, between, apart), indent=1)
    if "--keep" in argv:
        slug = re.sub(r"\W+", "_", chipcosts.chip()["name"].lower())
        collect.CACHE.parent.mkdir(parents=True, exist_ok=True)
        (collect.CACHE.parent / f"joules-{slug}.json").write_text(said)
    print(said)
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
