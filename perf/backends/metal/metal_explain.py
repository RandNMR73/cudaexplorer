"""One answer for one compute kernel on this Mac's GPU. Metal gives no counter but a timestamp, so every cause is the result of an experiment:

- how often each part ran and with how many lanes comes from a build that counts itself: exact.
- what memory, atomic operations, barriers and split SIMD groups cost comes from running the kernel again with only that one thing switched off.
- what the arithmetic costs is modelled: those counts times what each kind of operation costs on this chip (metal_facts.py).
What none of these accounts for stays unexplained. docs/PERF_METAL.md has the details.
"""
from __future__ import annotations

import hashlib
import os
import statistics
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import metal_air as A
import metal_facts as facts
import metal_run as R
from metal_plan import Plan, Refused

NEAR, MIDDLE = 4 << 10, 1 << 20                 # bytes that stay in a core's first cache (latency rises from 128 KB on), and in the cache all cores share (bandwidth falls from 4 to 8 MB on)
TARGET, MOST = 0.004, 0.06                      # seconds of a dispatch worth measuring, and the most that one may take here
SAYS = {
    "compute": ("arithmetic", None, None),
    "memory": ("memory beyond the GPU's caches", "Read less: keep the fields the kernel uses in their own buffers, use smaller types, and let neighbouring threads read neighbouring addresses.",
               "Only the distance of the accesses was changed, and the time went away."),
    "l1_miss": ("the first cache", "Make what each thread looks up smaller, or copy it to threadgroup memory.", "The data fits in the shared cache but not in a core's own."),
    "sync": ("atomics and barriers", "Add up inside each SIMD group first (simd_sum) and touch the shared value once; wait at fewer barriers.", "Without them the same work took less."),
    "divide": ("long operations", "Divide by a constant or multiply by a reciprocal; use a mask where the divisor is a power of two.", "A division goes through a unit that takes far fewer at a time."),
    "divergence": ("SIMD groups that split", "Give the 32 threads of a SIMD group the same path: sort the work by kind or by length.", "Lanes sat out while others of their SIMD group ran."),
    "imbalance": ("uneven threadgroups", "Spread the long pieces over all threadgroups, or split them.", "Most cores had finished while the last threadgroups still ran."),
    "occupancy": ("cores without work", "Start more threads, or use smaller threadgroups so that every core gets some.", "Several copies at once took hardly longer than one."),
    "launch": ("starting the threads", "Do more work in each thread, or put several small dispatches in one command buffer.", "An empty kernel of the same shape took this long."),
}


class Lab:
    """A kernel with its builds, its inputs and the GPU, ready to be timed in several ways."""

    def __init__(self, path, function, inputs, threads, folder, host, tag=""):
        self.path, self.host, self.folder, self.pipes, self.libs, self.cant = Path(path), host, folder, {}, {}, []
        self.text = R.air(self.path)
        self.k = A.Kernel(self.text, function)
        self.plan, self.tag = Plan(self.k, inputs, threads, tag), tag
        self.chip = host.ask("info")
        self.guard = 1 << 17                        # turns of a loop in one thread; more only once the time of this many is known
        counting, self.layout = self.k.counting(self.guard)
        empty = "#include <metal_stdlib>\nkernel void empty(uint i [[thread_position_in_grid]]) {}\n"
        src = Path(folder) / "empty.metal"
        src.write_text(empty)
        self.refs = Path(folder) / "ref.metal"
        name, kind, first, step = facts.OPS[0][:4]
        self.refs.write_text(facts.HEAD + facts.op_kernel(name, kind, first, step) + "kernel void empty(uint i [[thread_position_in_grid]]) {}\n")
        todo = {"own": self.text, "count": counting}
        self._variant(todo, "far")
        if any(o.atomic for o in self.k.ops()):
            self._variant(todo, "no atomics", atomics=False)
        if any(o.kind.startswith("air.wg.barrier") for o in self.k.ops()):
            self._variant(todo, "no barriers", barriers=False)
        if len(self.k.blocks) > 1:
            self._variant(todo, "alike", uniform=True)
        with ThreadPoolExecutor(4) as pool:
            ref = pool.submit(lambda: R.library(R.air(self.refs), folder, "ref"))
            self.libs = dict(zip(todo, pool.map(lambda x: R.library(x[1], folder, x[0].replace(" ", "_")), todo.items())))
            self.ref = ref.result()
        host.ask("buffer", id="out", bytes=16 << 10)
        host.ask("pipeline", id="ref", library=str(self.ref), function="op_float")
        host.ask("pipeline", id="empty", library=str(self.ref), function="empty")
        for name in todo:
            self.pipes[name] = host.ask("pipeline", id=tag + name, library=str(self.libs[name]), function=self.k.function)
        self.reference = {"id": "ref", "pipeline": "ref", "grid": [facts.Bench.REF, 1, 1], "group": [1024, 1, 1], "bind": {"0": {"buffer": "out"}, "1": R.raw(facts.CONST)}}
        # a loop that ends when memory says so could run for ever on a GPU nobody can interrupt, so such a kernel always runs with a guard
        self.main = "far" if self.k.tainted and "far" in self.pipes else "own"

    def _variant(self, todo, name, **how):
        try:
            todo[name] = self.k.switches(**how)
        except A.Cant as err:
            self.cant.append(f"Not tried without {({'no atomics': 'atomics', 'no barriers': 'barriers', 'alike': 'differences between lanes'}.get(name, name))}: {err}")

    def run(self, name, id=None, masks=None, copies=1):
        p, plan = self.pipes[name], self.plan
        group = plan.group(self.pipes["own"]["most_threads"], self.pipes["own"]["width"])
        while group[0] * group[1] * group[2] > p["most_threads"]:
            group[1 if group[1] > 1 else 0] //= 2
        return {"id": id or name, "pipeline": self.tag + name, "grid": plan.grid, "group": group, "copies": copies, "groups": plan.groups(),
                "bind": plan.bind(None if name == "own" else masks or {})}

    def count(self):
        """How often each block ran, for how many lanes, and how unevenly, for the grid as it is now."""
        plan, n = self.plan, len(self.layout["blocks"])
        for _ in range(5):                          # a buffer may turn out longer, and other contents reach further
            plan.place(self.host)
            r = self.run("count", masks={})
            groups = 1
            for a, b in zip(r["grid"], r["group"]):
                groups *= -(-a // b)
            self.host.ask("buffer", id=self.tag + "counts", bytes=4 * self.layout["words"] + 64)
            self.host.ask("buffer", id=self.tag + "groups", bytes=4 * groups + 64)
            r["bind"].update({str(A.COUNTS): {"buffer": self.tag + "counts"}, str(A.GROUPS): {"buffer": self.tag + "groups"}})
            got, _ = self.host.run([r], limit=2)
            w = self.host.words(self.tag + "counts", self.layout["words"])
            if w[4 * n]:
                if self.guard < 1 << 20 and got["count"][0].gpu * 8 < 0.3:
                    self.guard = 1 << 20
                    library = R.library(self.k.counting(self.guard)[0], self.folder, "count_more")
                    self.host.ask("pipeline", id=self.tag + "count", library=str(library), function=self.k.function)
                    continue
                raise Refused(f"A loop didn't end after {self.guard:,} turns with the inputs it had, so nothing more was run. Give its arguments with --set name=value, or fewer --threads.")
            grew = False
            for j, value in enumerate(self.layout["far"]):
                a = next(x for x in self.k.arguments if x["value"] == value)
                reach = w[4 * n + 2 + j] * 16
                if reach > plan.bytes_of(a) and a["name"] not in plan.inputs:
                    if w[4 * n + 2 + j] == 0xFFFFFFFF:
                        raise Refused(f"The kernel reaches before the start of {a['name']}, or far beyond any size, with the inputs made up for it. Give them with --set name=value.")
                    plan.size[a["name"]], grew = reach, True
                elif reach > plan.bytes_of(a):
                    raise Refused(f"The kernel reaches byte {reach:,} of {a['name']}, which has {plan.bytes_of(a):,} bytes. Give it more with --set {a['name']}=ELEMENTS.")
            if not grew:
                break
        else:
            raise Refused("The kernel reached further each time its buffers grew. Give their lengths with --set name=ELEMENTS.")
        self.seconds_counting = got["count"][0].gpu
        self.ran = {b: (w[4 * i] + (w[4 * i + 1] << 32), w[4 * i + 2] + (w[4 * i + 3] << 32)) for i, b in enumerate(self.layout["blocks"])}
        width = self.pipes["own"]["width"]
        if any(not s <= n <= s * width for n, s in self.ran.values()):      # it did happen: see `counting` in metal_air.py
            raise Refused("The copy of the kernel that counts itself gave counts that can't be right, so Apple's compiler changed what it does. Nothing was concluded from them.")
        self.work = self.host.words(self.tag + "groups", groups)
        self.group = r["group"]

    def grow(self):
        """From a small grid to the one asked for, in steps that can't come near a time that would hold up the screen."""
        plan, steps = self.plan, []
        while True:
            self.count()
            took = self.host.run([self.run(self.main)], samples=2, limit=0.3)[0][self.main][-1].gpu
            steps.append((plan.threads, took))
            if plan.grid == plan.most:
                break
            grid, size = list(plan.grid), dict(plan.size)
            for by in (4, 2) if plan.dims == 1 else (2,):
                plan.grid, plan.size = [min(m, g * by) for g, m in zip(grid, plan.most)], dict(size)
                more = plan.threads / (grid[0] * grid[1] * grid[2])
                # work can grow faster than the grid when a length is its size, so the last step's growth is used again. More than its cube is a jump, such as a
                # branch that the smallest grids never took, and not a rate. The copy that counts always runs first, and it ends every loop
                rate = min(took / steps[-2][1], more ** 3) if len(steps) > 1 and steps[-2][1] > 0 else more ** 2
                likely, counting = took * max(rate, more), self.seconds_counting * max(rate, more)
                too_big = any(plan.bytes_of(a) > 256 << 20 for a in plan.buffers)
                fits = not (likely > MOST and not plan.given or likely > 0.2 or counting > 0.5 or too_big)
                if fits:
                    break
            if not fits:
                plan.grid, plan.size, self.short = grid, size, True
                self.count()
                break
        self.steps = steps
        return self


def middle(rows, scale=1.0):
    """The middle of the samples in references, which cancels the clock."""
    return statistics.median(s.gpu / s.ref for s in rows) * scale


def measure(lab):
    """All the experiments, taken in turns so that a change of clock or another program's work falls on each alike."""
    k, far = lab.k, "far" in lab.pipes
    runs = [lab.run(lab.main, "own")]
    empty = {**lab.run("own"), "id": "empty", "pipeline": "empty", "bind": {}, "groups": {}}
    runs.append(empty)
    runs.append(lab.run(lab.main, "copies", copies=4))
    if far:
        near = {o.site: NEAR for o in k.sites}
        runs += [lab.run("far"), lab.run("far", "near", near), lab.run("far", "middle", {o.site: MIDDLE for o in k.sites})]
        hot = sorted((o for o in k.sites if k.base(o.pointer)), key=lambda o: -reached(lab, o))
        if len(hot) > 1:
            for o in hot[:4]:
                runs.append(lab.run("far", f"site {o.site}", {o.site: NEAR}))
        for name in ("no atomics", "no barriers"):
            if name in lab.pipes:
                runs.append(lab.run(name))
        if "alike" in lab.pipes and lanes_used(lab) < 0.97:
            runs.append(lab.run("alike", "alike", near))
    first, _ = lab.host.run(runs, samples=2, limit=0.4)
    lab.copies = 4
    for many in (16, 64):                       # four copies can't show that more than three quarters were free
        alone, together = first["own"][-1].gpu if "own" in first else first[lab.main][-1].gpu, first["copies"][-1].gpu
        if together > 1.5 * alone or alone * many / lab.copies > 0.2:
            break
        lab.copies = many
        runs[2] = lab.run(lab.main, "copies", copies=many)
        first.update(lab.host.run([runs[2]], samples=2, limit=0.4)[0])
    each = sum(s[-1].gpu for s in first.values())
    samples = max(5, min(25, int(1.6 / max(each + 0.0004 * len(runs), 1e-6))))
    got, stopped = lab.host.run(runs, samples=samples, limit=0.4, budget=4.0, reference=lab.reference, warm=0.15)
    return got


def reached(lab, o):
    """Bytes an access asked for in all."""
    block = next(b.name for b in lab.k.blocks if o in b.ops)
    return lab.ran[block][0] * o.bytes


def lanes_used(lab):
    """The part of the lanes that did something, over all operations."""
    did = had = 0
    for b in lab.k.blocks:
        w = sum(A.work(o) for o in b.ops)
        did += w * lab.ran[b.name][0]
        had += w * lab.ran[b.name][1] * lab.pipes["own"]["width"]
    return min(1.0, did / had) if had else 1.0


def arithmetic(lab, price):
    """What the operations would cost if each kind ran at the best speed measured: {(kind, file, line): references}."""
    out = {}
    for b in lab.k.blocks:
        times, skip = lab.ran[b.name][0], A.merged(b)
        for o in b.ops:
            p = A.price(o)
            if p is None or o.name in skip or p in ("private", "atomic", "barrier"):
                continue
            if p in ("device", "group"):
                each = price["store" if o.kind == "store" and p == "device" else p] * o.bytes
            elif p == "idiv64":
                each = price["idiv"] * 2 * A.lanes(o)
            else:
                each = price.get(p, price["int"]) * A.lanes(o)
            key = (p, o.file, o.line)
            out[key] = out.get(key, 0.0) + times * each
        if b.name in lab.k.loops and price.get("turn"):
            at = next(((o.file, o.line) for o in reversed(b.ops) if o.line), (None, None))
            out[("turn", *at)] = out.get(("turn", *at), 0.0) + times * price["turn"]
    return out


LONG = ("idiv", "idiv64", "fdiv", "sqrt", "rsqrt", "sin", "exp", "exp2", "log2")


def account(lab, got, price):
    """Shares of one dispatch's time, with what each rests on. Everything is in references."""
    own = middle(got["own"])
    shares, says = {}, {}

    def put(cause, share, source, evidence):
        if share > 0.004:
            shares[cause], says[cause] = share, (source, evidence)

    width, cores = lab.pipes["own"]["width"], R.cores()
    # 1. how much of the machine had nothing to do
    many = getattr(lab, "copies", 4)
    each = middle(got["copies"]) / many
    empty = min(own, middle(got["empty"]))
    idle = max(0.0, 1 - each / own)
    work = [w for w in lab.work if w] or [1]
    uneven = max(work) / (sum(lab.work) / len(lab.work)) if sum(lab.work) else 1.0
    if idle > 0.05:
        cause = "imbalance" if uneven >= 1.5 and len(lab.work) > (cores or 1) else "occupancy"
        put(cause, idle, "measured", f"{many} copies at once took {many * each / own:.2f} times as long as one, so {idle:.0%} of the GPU's time was free; "
            + f"{len(lab.work):,} threadgroup{'s' if len(lab.work) != 1 else ''}, the longest with {uneven:.1f} times the mean number of operations")
    left = 1 - sum(shares.values())
    # 2. what goes away when one thing is switched off
    whole = middle(got["far"]) if "far" in got else None
    parts, near = [], None

    def gone(name, base=None):
        return max(0.0, ((base if base is not None else whole) - middle(got[name])) / max(own, whole))
    noise = 0.02
    if whole:
        near, mid = gone("near"), min(gone("middle"), gone("near"))
        if mid > noise:
            parts.append(("memory", mid, "measured", f"with every access kept within {MIDDLE >> 20} MB the same instructions took {mid:.0%} less time"))
        if near - mid > noise:
            parts.append(("l1_miss", near - mid, "measured", f"keeping them within {NEAR >> 10} KB took another {near - mid:.0%} away"))
        sync = []
        for name, what in (("no atomics", "atomic operations made plain"), ("no barriers", "barriers left out")):
            if name in got and gone(name) > noise:
                sync.append((gone(name), what))
        if sync:
            parts.append(("sync", sum(x for x, _ in sync), "measured", "; ".join(f"with the {w} it took {x:.0%} less" for x, w in sync)))
        if "alike" in got:
            split = gone("alike", middle(got["near"]))
            if split > noise:
                parts.append(("divergence", split, "measured", f"{lanes_used(lab):.0%} of the lanes were in use (counted); with the {width} threads of each SIMD group going the same way it took {split:.0%} less"))
    if empty / own > noise:
        parts.append(("launch", empty / own, "measured", f"an empty kernel with the same threads took {empty / own:.0%} of the time"))
    total = sum(p[1] for p in parts)
    scale = left if total <= 1 else left / total
    for cause, share, source, evidence in parts:
        put(cause, share * scale, source, evidence)
    # 3. the arithmetic, from counts and prices
    left = max(0.0, 1 - sum(shares.values()))
    work = arithmetic(lab, price) if price else {}
    if price:
        long_, rest = sum(v for (p, _, _), v in work.items() if p in LONG), sum(v for (p, _, _), v in work.items() if p not in LONG)
        need = (long_ + rest) / own
        fit = min(1.0, left / need, lanes_used(lab) / need) if need else 0.0     # with half of the lanes idle, arithmetic is at most half of the time
        if long_ and long_ * fit / own > 0.01:
            put("divide", long_ * fit / own, "modelled", "counted divisions, roots and the like, times what each costs on this chip")
        put("compute", rest * fit / own, "modelled", "counted operations, times what each kind costs on this chip at its best"
            + (f"; that alone comes to {need:.0%} of the time, so some ran side by side" if need > left * 1.05 else ""))
    return own, shares, says, work


def lines(lab, got, shares, work, own):
    """The same time by source line: arithmetic from counts and prices, memory from switching off one access at a time."""
    rows = {}

    def add(o_or_place, cause, share):
        file, line = o_or_place
        if file and line and share > 0:
            row = rows.setdefault((file, line), {})
            row[cause] = row.get(cause, 0.0) + share

    model = {"compute": {k: v for k, v in work.items() if k[0] not in LONG}, "divide": {k: v for k, v in work.items() if k[0] in LONG}}
    for cause, part in model.items():
        total = sum(part.values())
        for (_, file, line), v in part.items():
            add((file, line), cause, shares.get(cause, 0) * v / total)
    k = lab.k
    memory = {c: shares.get(c, 0) for c in ("memory", "l1_miss")}
    if sum(memory.values()):
        alone = {o.site: max(0.0, middle(got["far"]) - middle(got[f"site {o.site}"])) for o in k.sites if f"site {o.site}" in got}
        known = [o for o in k.sites if k.base(o.pointer)]
        if len(known) == 1:
            alone = {known[0].site: 1.0}
        total = sum(alone.values())
        for o in k.sites:
            for c, share in memory.items():
                if total and alone.get(o.site):
                    add((o.file, o.line), c, share * alone[o.site] / total)
    for cause, pick in (("sync", lambda o: o.atomic or o.kind.startswith("air.wg.barrier")),):
        ops = [(o, lab.ran[b.name][0]) for b in k.blocks for o in b.ops if pick(o)]
        total = sum(n for _, n in ops)
        for o, n in ops:
            add((o.file, o.line), cause, shares.get(cause, 0) * n / total if total else 0)
    if shares.get("divergence"):
        lost = {}
        for b in k.blocks:
            n, s = lab.ran[b.name]
            for o in b.ops:
                w = A.work(o) * max(0, s * lab.pipes["own"]["width"] - n)
                if w and o.line:
                    lost[(o.file, o.line)] = lost.get((o.file, o.line), 0) + w
        total = sum(lost.values())
        for at, w in lost.items():
            add(at, "divergence", shares["divergence"] * w / total)
    out = []
    for (file, line), causes in rows.items():
        share = sum(causes.values())
        measured = sum(v for c, v in causes.items() if c in ("memory", "l1_miss"))
        out.append({"file": lab.path.name if Path(file) == lab.path.resolve() else file, "line": line, "share": min(1.0, share), "function": k.function,
                    "causes": [{"id": c, "share": min(1.0, v / share)} for c, v in sorted(causes.items(), key=lambda x: -x[1])], "source": "measured" if measured > 0.5 * share else "modelled"})
    return sorted(out, key=lambda r: -r["share"])


def energy_of(lab, meter, seconds):
    """Joules of one dispatch, from macOS's own count of the whole GPU while this one ran without a pause."""
    import energy
    if not meter.reader:
        return energy.unknown("macOS's energy counts, which this Mac didn't give: " + meter.why)
    import time
    a = meter.read()
    time.sleep(0.25)
    b = meter.read()
    got = lab.host.ask("again", run=lab.run(lab.main), seconds=0.35)
    c = meter.read()
    rest, on = meter.between(a, b), meter.between(b, c)
    if on["joules"] is None or rest["joules"] is None or not got["count"]:
        return energy.unknown("the GPU's energy channel, which this macOS doesn't have")
    each, wall = on["joules"] / got["count"], on["seconds"] / got["count"]
    idle = min(each, rest["joules"] / rest["seconds"] * wall)
    return energy.of(each, wall, kind="estimate", source="measured",
                     covers="the whole GPU for one dispatch, by macOS's own estimate, while this kernel ran without a pause; it includes drawing the screen and any other program on the GPU, and not the memory's energy",
                     idle={"joules": idle, "kind": "estimate", "why": f"the GPU used {rest['joules'] / rest['seconds']:.2g} W just before, without this kernel"},
                     clock={"hz": on["hz"], "most": max(R.clocks().values(), default=None), "kind": "measured"} if on["hz"] else None, throttle=on["held"])


def why(request) -> dict:
    before = os.getloadavg()[0]
    with tempfile.TemporaryDirectory(prefix="perf-metal-") as folder, R.Host() as host:
        meter = R.Meter()
        try:
            lab = Lab(request.path, request.function, request.inputs, request.threads, folder, host).grow()
            got = measure(lab)
            used = energy_of(lab, meter, got)
        finally:
            meter.close()
        return record(lab, got, used, before)


# Causes to trust less, and what the grade of 25 December 2026 showed of each (docs/PERF_METAL.md). A new grade changes these lines, not the ranking.
LESS_SURE = {
    "sync": "Of two held-out kernels that wait for each other, it named one right.",
    "imbalance": "It missed the one held-out kernel with uneven work. The fault behind that is mended, but no new held-out kernel has shown it yet.",
    "divergence": "It named neither of the two kernels whose lanes split: arithmetic came out a little larger both times.",
}
# Two shares closer than this are a tie, and the answer names both. The reason is the tuning case checker: its fix saved 48%, while divergence was given 44%, so a share can
# be off by about 5 points, and the difference between two of them by about 10. In the other tuning cases the first two shares were about 50 points apart or more.
TIE = 0.10
SHORT = 1e-4                                    # seconds. Below it, starting the threads and a few microseconds of anything else are a large part of a dispatch


def tied(causes) -> bool:
    """Whether the first two causes are too close to say which one is larger. The order of the causes stays that of their shares."""
    return len(causes) > 1 and causes[0]["share"] - causes[1]["share"] < TIE


def doubts(causes, seconds=None) -> tuple:
    """(a short note for the answer itself, or "", and the reasons for the caveats). `seconds` is the time of one dispatch, None for a whole program."""
    short, why = [], []
    first = causes[0]["id"] if causes else None
    if first in LESS_SURE:
        short.append(f"{first} is a cause it has named wrongly or missed before")
        why.append(f"Be careful with {first} as the first cause. {LESS_SURE[first]}")
    if tied(causes):
        short.append("the first two causes are too close to rank")
        why.append(f"The shares of {first} and {causes[1]['id']} are less than {TIE * 100:.0f} points apart. A share can be off by about 5, so either may be the larger one: look at both.")
    if seconds is not None and seconds < SHORT:
        short.append("a dispatch under 0.1 ms gives unsure shares")
        why.append("One dispatch takes under 0.1 ms, so starting it and small disturbances weigh heavily in every share. Ask again with more --threads.")
    return ("Less sure: " + "; ".join(short) + "." if short else ""), why


def record(lab, got, used, before) -> dict:
    costs = facts.known(lab.chip["name"])
    price = costs["price"] if costs else None
    own, shares, says, work = account(lab, got, price)
    rows, width = got["own"], lab.pipes["own"]["width"]
    t = sorted(s.gpu for s in rows)
    value, low, high = statistics.median(t), t[len(t) // 10], t[-1 - len(t) // 10]
    left = max(0.0, 1 - sum(shares.values()))
    causes = [{"id": c, "share": s, "source": says[c][0], "evidence": says[c][1], "detail": SAYS[c][0]} for c, s in sorted(shares.items(), key=lambda x: -x[1])]
    load, caveats = [round(before, 1), round(os.getloadavg()[0], 1)], []
    spread = sorted(s.gpu / s.ref for s in rows)
    wide = spread[-1 - len(spread) // 4] / spread[len(spread) // 4] - 1
    reliable = wide < 0.25 and len(rows) >= 5
    if not reliable:
        caveats.append(f"Don't act on this one: half of the {len(rows)} runs differed by {wide:.0%} or more, so something else was using the GPU. Run it again.")
    caveats.append("Metal lets a program read no hardware counter on this Mac but a timestamp, so the causes come from running changed copies of the kernel, each with one thing switched off, and the counts from a copy that counts itself.")
    if costs is None:
        caveats.append(f"What each operation costs on {lab.chip['name']} hasn't been measured, so the arithmetic is part of what is unexplained. Measure it: python3 perf/backends/metal/metal_facts.py --turn, until it ends with 0.")
    elif costs["chip"] != lab.chip["name"]:
        caveats.append(f"The costs are those of {costs['chip']}.")
    if lab.main != "own":
        caveats.append("How long a loop runs depends on what is in memory, so the kernel was timed with a guard in that loop, which costs a little itself.")
    if getattr(lab, "short", False):
        caveats.append(f"The grid was kept at {lab.plan.threads:,} threads, so that no dispatch holds up the screen or needs too much memory.")
    unknown = [o for o in lab.k.sites if lab.k.base(o.pointer) is None]
    if unknown:
        caveats.append(f"{len(unknown)} accesses couldn't be followed to one buffer, so what they cost is in what is unexplained.")
    if "far" in got and middle(got["far"]) > 1.15 * own:
        caveats.append(f"The build whose accesses can be moved took {middle(got['far']) / own - 1:.0%} longer than your kernel, so the memory shares are less sure.")
    caveats += lab.cant
    most = lab.pipes["own"]["most_threads"]
    if most < 1024:
        caveats.append(f"A threadgroup can hold only {most} threads of this kernel, because each needs many registers or much memory.")
    hz = (costs["reference_cycles"] / statistics.median(s.ref for s in rows)) if costs else None
    if hz and R.clocks() and hz < 0.8 * max(R.clocks().values()):
        caveats.append(f"The GPU ran at about {hz / 1e6:.0f} MHz of at most {max(R.clocks().values()) / 1e6:.0f}. macOS raises the clock only when the GPU stays busy, so the same kernel can be faster in a busy program.")
    bytes_ = sum(reached(lab, o) for o in lab.k.sites)
    limit = None
    if price and work:
        scale = value / own
        limit = {"value": sum(work.values()) * scale if sum(work.values()) < own else value, "unit": "s", "reason": "arithmetic, with each kind of operation at the best speed measured on this chip", "source": "modelled"}
    idle = shares.get("imbalance", 0) + shares.get("occupancy", 0)
    units = [{"id": "gpu", "kind": "GPU", "parent": None, "busy": max(0.0, 1 - idle), "share": 1.0, "causes": [{"id": c["id"], "share": c["share"]} for c in causes], "source": "measured"},
             {"id": "memory", "kind": "memory", "parent": None, "busy": 0.0 if not bytes_ else min(1.0, shares.get("memory", 0)), "share": 0.0, "causes": [], "source": "measured"},
             {"id": "cpu", "kind": "the program's thread", "parent": None, "busy": 1.0, "share": 0.0, "causes": [], "source": "measured"}]
    moves = [{"from": "memory", "to": "gpu", "bytes": sum(reached(lab, o) for o in lab.k.sites if o.kind != "store"), "busy": None, "limit": max(costs["read"].values()) if costs else None, "source": "measured"},
             {"from": "gpu", "to": "memory", "bytes": sum(reached(lab, o) for o in lab.k.sites if o.kind == "store"), "busy": None, "limit": None, "source": "measured"}]

    def op(name, key, cause, unit):
        s = sorted(getattr(x, key) for x in rows)
        return {"name": name, "unit": unit, "with": "the GPU", "cause": cause, "count": len(s), "failed": 0, "blocking": None, "bytes": None, "file": None, "line": None, "source": "measured",
                "seconds": {"total": sum(s), "median": statistics.median(s), "p99": None, "longest": s[-1]}}
    operations = [op("build the command buffer", "encode", "launch", "cpu"), op("hand it over", "commit", "launch", "cpu"), op("wait for the GPU to start", "queue", "launch", "cpu"),
                  op("wait to be told that it finished", "notify", "launch", "cpu")]
    spans, at = [], 0.0
    for unit, name, key, cause in (("cpu", "build and hand over", None, None), ("cpu", "wait for the GPU to start", "queue", "launch"), ("gpu", lab.k.function, "gpu", None), ("cpu", "wait to be told", "notify", "launch")):
        took = statistics.median(s.encode + s.commit for s in rows) if key is None else statistics.median(getattr(s, key) for s in rows)
        spans.append({"unit": unit, "name": name, "start": at, "end": at + took, "cause": cause, "source": "measured"})
        at += took
    top = causes[0] if causes else None
    advice, near = [], sum(shares.get(x, 0) for x in ("memory", "l1_miss"))
    for c in causes:
        _, try_, because = SAYS[c["id"]]
        if try_ and c["share"] > 0.05:
            advice.append({"cause": c["id"], "try": try_, "predicted": {"low": round(max(0.01, 0.5 * (1 - (near if c["id"] in ("memory", "l1_miss") else c["share"]))), 3), "high": round(1 - 0.4 * c["share"], 3)}, "why": because})
    ms = f"{value * 1e3:.3g} ms" if value > 1e-3 else f"{value * 1e6:.3g} us"
    if top and top["share"] > left:
        answer = f"{lab.k.function} takes {ms} a dispatch of {lab.plan.threads:,} threads; {top['share']:.0%} of it is {top['detail']}."
        if tied(causes):
            answer = f"{lab.k.function} takes {ms} a dispatch of {lab.plan.threads:,} threads; {top['share']:.0%} of it is {top['detail']} and {causes[1]['share']:.0%} is {causes[1]['detail']}."
        elif top["id"] == "compute":
            answer = f"{lab.k.function} takes {ms} a dispatch of {lab.plan.threads:,} threads, and {top['share']:.0%} of it is arithmetic at the speed this GPU reaches, so only less work makes it faster."
    else:
        answer = f"{lab.k.function} takes {ms} a dispatch of {lab.plan.threads:,} threads; most of it, {left:.0%}, isn't explained."
    wait = sum(statistics.median(getattr(s, x) for s in rows) for x in ("encode", "commit", "queue", "notify"))
    if wait > 0.5 * value:
        answer += f" Starting and waiting for one such dispatch costs the program another {wait * 1e6:.0f} us."
    note, why = doubts(causes, value)
    answer, caveats = f"{answer} {note}".strip(), why + caveats
    if not reliable:
        answer = "Not reliable, the GPU was shared. " + answer
    return {"format": 1, "backend": "metal",
            "target": {"name": f"{lab.chip['name']} GPU", "detail": f"{R.cores() or '?'} cores, SIMD width {width}, macOS {lab.chip['system']}, {R.version()}", "load": load, "cores": R.cores(), "reliable": reliable},
            "subject": {"file": str(lab.path), "function": lab.k.function, "digest": hashlib.sha256(lab.path.read_bytes()).hexdigest()},
            "workload": {"inputs": {**lab.plan.words(), "threadgroup": " x ".join(map(str, lab.group[:lab.plan.dims]))}, "generated": True},
            "metric": {"name": "GPU time of a dispatch", "unit": "s", "value": value, "low": low, "high": high, "samples": len(rows), "source": "measured"},
            "limit": limit, "causes": causes, "unexplained": left, "units": units, "moves": moves, "spans": spans, "timeline": {"aligned": True, "complete": False},
            "operations": operations, "lines": lines(lab, got, shares, work, own), "advice": advice, "caveats": caveats, "answer": answer, "energy": used}


def prove(slow, fixed, case, pairs=11) -> dict:
    """New cost over old: both kernels with inputs made by the same rules, run in turns. The ratio is of neighbours, so a change of clock falls on both."""
    with tempfile.TemporaryDirectory(prefix="perf-metal-") as folder, R.Host() as host:
        labs = []
        for i, f in enumerate((slow, fixed)):
            d = Path(folder) / str(i)
            d.mkdir()
            threads = case.get("fixed_threads", case.get("threads")) if i else case.get("threads")
            labs.append(Lab(f, case.get("function"), case.get("inputs"), threads, d, host, tag=f"{i} "))
        a, b = labs
        a.grow()
        if "fixed_threads" not in case:
            b.plan.most = list(a.plan.grid)
        b.grow()
        if "fixed_threads" not in case and b.plan.grid != a.plan.grid:
            a.plan.grid = list(b.plan.grid)
            a.count()
        runs = [a.run(a.main, "slow"), b.run(b.main, "fixed")]
        got, _ = host.run(runs, samples=2 * pairs, limit=0.4, budget=6, reference=a.reference, warm=0.15)
        ratios = sorted(y.gpu / x.gpu for x, y in zip(got["slow"], got["fixed"]))
    if len(ratios) < 5:
        raise Refused("The two versions take too long to be run in turns.")
    cut = max(1, len(ratios) // 10)
    return {"ratio": statistics.median(ratios), "low": ratios[cut], "high": ratios[-1 - cut], "pairs": len(ratios)}
