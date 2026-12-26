"""One answer for a whole program that uses Metal, started by a command: `why --on metal --run python3 train.py`.

A small library loaded into it (metal_watch.m) notes when each command buffer was handed over, ran, and was known to be done. So every moment of the run is one of:
the GPU ran kernels, it only copied, it stood idle although work had been handed over, or it stood idle because the program had given it nothing.
Why a kernel is slow inside isn't seen here; a .metal file can be asked about by itself.
"""
from __future__ import annotations

import hashlib
import json
import os
import statistics
import subprocess
import tempfile
import time
from pathlib import Path

import metal_run as R
from metal_explain import doubts, tied

LIMIT = 300                                     # seconds for one run of the program
KEEP = 400                                      # spans kept, the longest first
SAYS = {
    "launch": ("starting work and waiting for it", "Give the GPU more in each command buffer: evaluate less often, read results back only when they are needed, and batch small operations.",
               "The GPU stood idle between the moment work was handed over and its start, or from its end until the program went on."),
    "overhead": ("the program's own work between command buffers", "Move that work off the loop or onto the GPU, or prepare the next input while the GPU runs.", "The GPU had nothing to do while the program ran code of its own."),
    "transfer": ("copies", "Leave data where it is: the CPU and the GPU of this Mac share their memory.", "The GPU did nothing but copy."),
}


class Unwatched(Exception):
    """The program couldn't be explained, and the text says why."""


def start(command, folder=None):
    """(seconds from start to end, when it began). With a folder, watched."""
    env = dict(os.environ)
    if folder:
        library = R.built("metal_watch.m", "watch", "-dynamiclib")
        env.update(KX_METAL_LOG=str(folder), DYLD_INSERT_LIBRARIES=str(library))
    t = time.monotonic()
    try:
        r = subprocess.run(list(command), env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=LIMIT)
    except FileNotFoundError as err:
        raise Unwatched(f"There is no program called {command[0]}.") from err
    except subprocess.TimeoutExpired as err:
        raise Unwatched(f"The program was stopped after {LIMIT} seconds.") from err
    took = time.monotonic() - t
    if r.returncode:
        raise Unwatched(f"The program ended with {r.returncode}: {r.stderr.decode(errors='replace').strip()[-600:]}")
    return took, t


def read(folder):
    """The notes of the process that used the GPU most: {"begin", "end", "buffers", "waits", "pipelines", "others"}."""
    found = []
    for f in Path(folder).glob("*.jsonl"):
        rows = []
        for x in f.read_text(errors="replace").splitlines():
            try:
                rows.append(json.loads(x))
            except ValueError:
                continue                            # the last line of a process that was stopped
        d = {"begin": next((r["at"] for r in rows if r["t"] == "begin"), None), "end": next((r["at"] for r in rows if r["t"] == "exit"), None)}
        for name, t in (("buffers", "buffer"), ("waits", "wait"), ("pipelines", "pipeline")):
            d[name] = sorted((r for r in rows if r["t"] == t), key=lambda r: r["start"])
        found.append(d)
    used = [d for d in found if d["buffers"]]
    if not used:
        raise Unwatched("The program ended without handing the GPU any compute work through Metal, or macOS kept the watching library out. It does that for Apple's own programs, such as "
                        "/usr/bin/python3, for scripts started through /usr/bin/env, and for apps signed with a hardened runtime. Name the program itself, such as /opt/homebrew/bin/python3.")
    top = max(used, key=lambda d: sum(b["end"] - b["start"] for b in d["buffers"]))
    top["others"] = len(used) - 1
    return top


def union(parts):
    out = []
    for a, b in sorted(p for p in parts if p[1] > p[0]):
        if out and a <= out[-1][1]:
            out[-1][1] = max(out[-1][1], b)
        else:
            out.append([a, b])
    return out


def length(parts):
    return sum(b - a for a, b in parts)


def minus(whole, away):
    """What is left of merged intervals after others are taken out."""
    out, j = [], 0
    for a, b in whole:
        while j < len(away) and away[j][1] <= a:
            j += 1
        i = j
        while i < len(away) and away[i][0] < b:
            if away[i][0] > a:
                out.append([a, away[i][0]])
            a = max(a, away[i][1])
            i += 1
        if a < b:
            out.append([a, b])
    return out


def account(d, begin, end):
    """Every moment from begin to end, given to one thing: {name: intervals}, in the order that wins."""
    buffers = [b for b in d["buffers"] if b["end"] > b["start"] > 0]
    kernels = union([b["start"], b["end"]] for b in buffers if b["kernels"])
    copies = minus(union([b["start"], b["end"]] for b in buffers if not b["kernels"] and b["copies"]), kernels)
    busy = union([*map(list, kernels), *map(list, copies)])
    handed = minus(union([[b["commit"], b["start"]] for b in buffers] + [[b["end"], b["done"]] for b in buffers]), busy)
    taken = union([*map(list, busy), *map(list, handed)])
    first = min((b["commit"] for b in buffers), default=end)
    own = minus([[first, end]], taken)
    return {"kernels": kernels, "copies": copies, "handed": handed, "own": own, "before": [[begin, first]] if first > begin else []}


def rank(rows, width) -> int:
    """How many of the unknowns a set of equations can tell apart."""
    rows, r = [list(map(float, x)) for x in rows], 0
    for c in range(width):
        best = max(range(r, len(rows)), key=lambda i: abs(rows[i][c]), default=None)
        if best is None or abs(rows[best][c]) < 1e-6:
            continue
        rows[r], rows[best] = rows[best], rows[r]
        for i in range(r + 1, len(rows)):
            f = rows[i][c] / rows[r][c]
            if f:
                rows[i] = [x - f * y for x, y in zip(rows[i], rows[r])]
        r += 1
    return r


def by_kernel(buffers):
    """What each kernel cost: [{names, count, threads, seconds, source}], the costliest first.

    Metal gives one time for a command buffer. Where it held one kernel, that is the kernel's time, measured. Where kernels are mixed in different amounts, a fit of
    the times to the amounts tells them apart (modelled). Kernels that always come in the same amounts stay together as one entry, and when the mixes
    are too few to solve for, each mix is an entry.
    """
    held = [(b["end"] - b["start"], {n: float(v[1] or v[0]) for n, v in b["kernels"].items()}) for b in buffers if b["kernels"]]
    total = {}
    for _, w in held:
        for n, v in w.items():
            total[n] = total.get(n, 0.0) + v
    alike = {}
    for n in total:
        alike.setdefault(tuple(round(w.get(n, 0.0) / total[n], 7) for _, w in held), []).append(n)
    groups = [(names, column) for column, names in alike.items()]
    # one unknown a group, the seconds it cost in all; each buffer says how much of each group it held
    each = sorted({tuple(c[i] for _, c in groups) for i in range(len(held))}, reverse=True)
    if len(groups) > 1 and (len(groups) > 80 or rank([[x * len(held) for x in r] for r in each], len(groups)) < len(groups)):
        mixes = {}                                  # they can't be told apart, but what each mix of kernels cost is measured
        for b in buffers:
            if b["kernels"]:
                m = mixes.setdefault(tuple(sorted(b["kernels"])), {"count": 0, "threads": 0, "seconds": 0.0, "source": "measured"})
                m["seconds"] += b["end"] - b["start"]
                m["count"] += sum(v[0] for v in b["kernels"].values())
                m["threads"] += sum(v[1] for v in b["kernels"].values())
        return sorted(({"names": list(names), **m} for names, m in mixes.items()), key=lambda k: -k["seconds"])
    cost = [sum(t for (t, _), x in zip(held, c) if x) for _, c in groups]
    for _ in range(200):                            # multiplicative steps toward the times seen, which can't go below 0
        guess = [sum(k * c[i] for k, (_, c) in zip(cost, groups)) for i in range(len(held))]
        cost = [k * (sum(x * t / g for (t, _), g, x in zip(held, guess, c) if g and x) / sum(c)) for k, (_, c) in zip(cost, groups)]
    out = []
    for k, (names, c) in zip(cost, groups):
        alone = all(set(w) <= set(names) for (_, w), x in zip(held, c) if x)
        out.append({"names": names, "count": sum(b["kernels"][n][0] for b in buffers for n in names if n in b["kernels"]), "threads": sum(b["kernels"][n][1] for b in buffers for n in names if n in b["kernels"]),
                    "seconds": sum(t for (t, _), x in zip(held, c) if x) if alone else k, "source": "measured" if alone else "modelled"})
    return sorted(out, key=lambda k: -k["seconds"])


def label(names, seen, most=70):
    """A stage's name: the kernel, or the kernels that can't be told apart, cut to fit."""
    short = [n if len(n) <= 40 else n[:37] + "..." for n in names]
    text = " + ".join(short[:3]) + (f" and {len(short) - 3} more" if len(short) > 3 else "")
    text = text if len(text) <= 2 * most else text[:2 * most - 3] + "..."
    n, base = 2, text
    while text in seen:
        text, n = f"{base} #{n}", n + 1
    seen.add(text)
    return text


def why(request) -> dict:
    import energy
    command, once = request.command, bool(request.options.get("once"))
    before, meter = os.getloadavg()[0], R.Meter()
    try:
        plain = None if once else start(command)[0]
        with tempfile.TemporaryDirectory(prefix="perf-metal-") as tmp:
            a = meter.read()
            took, began = start(command, tmp)
            seen = meter.between(a, meter.read())
            d = read(tmp)
    finally:
        meter.close()
    used = energy.unknown("macOS's energy counts, which this Mac didn't give") if seen["joules"] is None or seen["seconds"] < 0.25 else energy.of(
        seen["joules"], seen["seconds"], kind="estimate", source="measured", throttle=seen["held"],
        covers="the whole GPU during the watched run, by macOS's own estimate, with the screen's drawing and every other program on it; the cores and the memory aren't in it",
        clock={"hz": seen["hz"], "most": max(R.clocks().values(), default=None), "kind": "measured"} if seen["hz"] else None)
    return record(request, d, took, plain, used, before)


def record(request, d, took, plain, used, before) -> dict:
    begin = d["begin"]
    end = d["end"] or max(b["done"] for b in d["buffers"])
    whole = max(took, end - begin)                  # starting the process and taking it down are in it too
    parts = account(d, begin, end)
    outside = max(0.0, whole - (end - begin))
    kernels = by_kernel(d["buffers"])
    shares, says = {}, {}

    def put(cause, seconds, evidence, detail=None):
        if seconds / whole > 0.002:
            shares[cause], says[cause] = min(1.0, seconds / whole), (evidence, detail or SAYS[cause][0])
    n = len(d["buffers"])
    put("launch", length(parts["handed"]), f"the GPU stood idle for {length(parts['handed']) * 1e3:.0f} ms while work was on its way to it or back: {n:,} command buffers, {length(parts['handed']) / n * 1e6:.0f} us each")
    own, start_up = length(parts["own"]), length(parts["before"]) + outside
    put("overhead", own + start_up, f"the GPU had nothing to do for {(own + start_up) * 1e3:.0f} ms: {start_up * 1e3:.0f} ms before the first command buffer and around the program, {own * 1e3:.0f} ms between and after them")
    put("transfer", length(parts["copies"]), f"the GPU only copied for {length(parts['copies']) * 1e3:.0f} ms")
    busy = length(parts["kernels"])
    left = max(0.0, 1 - sum(shares.values()))
    causes = [{"id": c, "share": s, "source": "measured", "evidence": says[c][0], "detail": says[c][1]} for c, s in sorted(shares.items(), key=lambda x: -x[1])]
    units = [{"id": "gpu", "kind": "GPU", "parent": None, "busy": min(1.0, (busy + length(parts["copies"])) / whole), "share": 1.0, "causes": [], "source": "measured"},
             {"id": "cpu", "kind": "the program", "parent": None, "busy": min(1.0, (own + start_up) / whole), "share": 0.0, "causes": [], "source": "measured"}]
    spans = []
    for unit, name, key, cause in (("gpu", "kernels", "kernels", None), ("gpu", "copies", "copies", "transfer"), ("gpu", "on its way", "handed", "launch"), ("gpu", "nothing to do", "own", "overhead"), ("gpu", "before any work", "before", "overhead")):
        spans += [{"unit": unit, "name": name, "start": max(0.0, a - begin), "end": max(0.0, b - begin), "cause": cause, "source": "measured"} for a, b in parts[key]]
    many = len(spans)
    spans = sorted(sorted(spans, key=lambda s: s["start"] - s["end"])[:KEEP], key=lambda s: s["start"])
    gpu = sum(k["seconds"] for k in kernels) or 1.0
    seen = set()
    for k in kernels:
        k["name"] = label(k["names"], seen)
    stages = [{"name": k["name"], "parent": None, "share": k["seconds"] / gpu, "causes": [], "limit": None, "bytes": None, "saves": None, "source": k["source"]} for k in kernels[:40]]
    waits = [w["end"] - w["start"] for w in d["waits"]]
    operations = [{"name": "wait for the GPU (waitUntilCompleted)", "unit": "cpu", "with": "the GPU", "cause": "launch", "count": len(waits), "failed": 0, "blocking": None, "bytes": None, "file": None, "line": None,
                   "source": "measured", "seconds": {"total": sum(waits), "median": statistics.median(waits), "p99": None, "longest": max(waits)}}] if waits else []
    built = [p["end"] - p["start"] for p in d["pipelines"]]
    if built:
        operations.append({"name": "make a kernel ready to run (compile or load)", "unit": "cpu", "with": "Metal's compiler", "cause": "overhead", "count": len(built), "failed": 0, "blocking": None, "bytes": None,
                           "file": None, "line": None, "source": "measured", "seconds": {"total": sum(built), "median": statistics.median(built), "p99": None, "longest": max(built)}})
    caveats = ["Why the kernels themselves take as long as they do isn't seen here, so the time they ran is what is unexplained. Ask about a kernel's .metal file for that.",
               "Which source line handed over the work isn't known: Metal doesn't say, and the program wasn't stopped to look."]
    if plain is None:
        caveats.append("The program was started once, watched.")
    else:
        caveats.append(f"The program was started twice: {plain:.2f} s as it is, {took:.2f} s watched. The shares are those of the watched run.")
    if any(len(k["names"]) > 1 for k in kernels):
        caveats.append("Kernels named together ran in the same command buffers, and Metal gives this Mac one time for each buffer, so their times can't be told apart.")
    if any(k["source"] == "modelled" for k in kernels):
        caveats.append("Several kernels shared a command buffer, and Metal gives this Mac one time for all of them. How it divides over the kernels is a fit to the counts, not a measurement.")
    if d["others"]:
        caveats.append(f"{d['others']} other process{'es' if d['others'] > 1 else ''} of the program used the GPU too and {'are' if d['others'] > 1 else 'is'} not in this answer.")
    if many > KEEP:
        caveats.append(f"Only the {KEEP} longest of {many:,} spans are kept.")
    failed = sum(bool(b["failed"]) for b in d["buffers"])
    if failed:
        caveats.append(f"{failed} command buffers failed.")
    advice = []
    for c in causes:
        if c["share"] > 0.05:
            _, try_, because = SAYS[c["id"]]
            fixed = start_up / whole if c["id"] == "overhead" else 0.0      # starting the program stays
            room = max(0.0, c["share"] - fixed)
            advice.append({"cause": c["id"], "try": try_, "why": because, "predicted": {"low": round(max(0.01, 0.5 * (1 - room)), 3), "high": round(1 - 0.4 * room, 3)}, "at_most": round(room, 3)})
    top = causes[0] if causes else None
    name = Path(next((x for x in reversed(request.command) if Path(x).suffix), request.command[0])).name
    if top and top["share"] > left:
        answer = f"{name} takes {whole:.2f} s, and {top['share']:.0%} of that is {top['detail']}; the GPU ran kernels for {busy / whole:.0%}."
    else:
        answer = f"{name} takes {whole:.2f} s, and the GPU ran kernels for {busy / whole:.0%} of it" + (f", the costliest {kernels[0]['name']} ({kernels[0]['seconds'] / gpu:.0%} of the GPU's time)." if kernels else ".")
    if tied(causes) and top["share"] > left:
        answer = f"{name} takes {whole:.2f} s; {top['share']:.0%} of that is {top['detail']} and {causes[1]['share']:.0%} is {causes[1]['detail']}; the GPU ran kernels for {busy / whole:.0%}."
    note, why_ = doubts(causes)
    answer, caveats = f"{answer} {note}".strip(), why_ + caveats
    value = plain if plain is not None else took
    path = request.path
    digest = hashlib.sha256(Path(path).read_bytes()).hexdigest() if path and Path(path).is_file() else hashlib.sha256(" ".join(request.command).encode()).hexdigest()
    chip = subprocess.run(["sysctl", "-n", "machdep.cpu.brand_string"], stdout=subprocess.PIPE, text=True).stdout.strip() if Path("/usr/sbin/sysctl").exists() else "Apple"
    return {"format": 1, "backend": "metal", "target": {"name": f"{chip} GPU", "detail": "the program as it is, with a library loaded into it that notes its command buffers", "load": [round(before, 1), round(os.getloadavg()[0], 1)], "cores": R.cores()},
            "subject": {"file": str(path or request.command[0]), "function": None, "digest": digest}, "workload": {"inputs": " ".join(request.command), "generated": False},
            "metric": {"name": "time of the whole program" + ("" if plain is not None else ", while watched"), "unit": "s", "value": value, "low": min(value, took), "high": max(value, took), "samples": 1 if plain is None else 2, "source": "measured"},
            "limit": {"value": busy, "unit": "s", "reason": "the kernels alone, with nothing between them", "source": "measured"}, "causes": causes, "unexplained": left, "units": units, "moves": [],
            "spans": spans, "timeline": {"aligned": True, "complete": many <= KEEP}, "stages": stages, "operations": operations, "lines": [], "advice": advice, "caveats": caveats, "answer": answer, "energy": used}


def prove(slow, fixed, case, pairs=7) -> dict:
    """New cost over old: both programs as they are, in turns."""
    def command(f):
        return [str(f) if x == "./" + case["file"] else x for x in case["run"]]
    ratios = []
    start(command(slow)), start(command(fixed))     # the first run of each fills the caches of files and compiled kernels
    for i in range(pairs):
        got = {}
        for j, f in ((0, slow), (1, fixed)) if i % 2 == 0 else ((1, fixed), (0, slow)):
            got[j] = start(command(f))[0]
        ratios.append(got[1] / got[0])
    ratios.sort()
    return {"ratio": statistics.median(ratios), "low": ratios[1], "high": ratios[-2], "pairs": pairs}
