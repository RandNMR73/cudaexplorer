"""One answer for one kernel, on a real card in the person's own studio: run it plain, time its warps' waits, trace one warp, and account for
the time. Also the A/B run that proves a fix. The arithmetic is in cuda_waits.py; docs/PERF_GPU.md says what each number rests on."""
from __future__ import annotations

import hashlib
import re
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import cuda_explain as explain
import cuda_plan
import cuda_stages
import cuda_studio
import cuda_waits as waits
import energy

QUERIES = {
    "points": "SELECT * FROM points", "meta": "SELECT * FROM meta",
    "sms": "SELECT sm, warps, ctas, t_entry, t_exit, live FROM sms",
    "fires": "SELECT point, avg(gap) gap, avg(wait) wait FROM stamps WHERE home=1 GROUP BY point",
    "life": "SELECT count(*) warps, sum(cy) cy, min(t_entry) t0, max(t_exit) t1 FROM warps"}
SAYS = {    # cause -> (the hardware's own words, what to try, why that should help)
    "compute": ("instructions issued", None, None),
    "memory": ("device memory", "Read less: keep the fields a kernel uses in their own arrays, use smaller types, or do more work on data already loaded.",
               "The warps wait for device memory."),
    "l1_miss": ("L2 cache", "Read neighbouring addresses together so that each cache line is used whole.", "The warps wait for the L2 cache."),
    "dependency": ("fixed-latency wait", "Interleave independent work, for example by unrolling the loop, so that a result is ready when it is used.",
                   "The schedulers waited for results of ordinary instructions."),
    "sync": ("atomics and barriers", "Add up inside each block first, in shared memory, and touch the shared value once a block; wait at fewer barriers.",
             "Warps queue at one address or wait for each other."),
    "divide": ("long operations", "Use single precision (a trailing f on constants), and multiply by a reciprocal in place of dividing.",
               "These instructions go through a unit that takes far fewer at a time."),
    "divergence": ("warp divergence", "Give the threads of a warp the same path: sort the work by kind, or compute both sides without a branch.",
                   "Lanes sat out while others in their warp ran."),
    "imbalance": ("uneven SMs", "Split the largest blocks' work over all blocks.", "Most SMs had finished while the last ones still ran."),
    "occupancy": ("too few warps", "Fit more blocks on each SM: use less shared memory and fewer registers, or launch more blocks.",
                  "The schedulers had too few warps to pick from."),
    "launch": ("kernel start", "Launch fewer, larger blocks.", "Warps waited for their block's own numbers at the start."),
}


class Launch:
    """One source file built in the studio with a launch plan of its own."""

    def __init__(self, studio, path, function=None, inputs=None, name=None, plan_name=None):
        self.path = Path(path)
        self.text, self.kernel, self.plan = cuda_plan.read(path, function, inputs)
        self.function = self.kernel["name"]
        digest = hashlib.sha256(self.path.read_bytes()).hexdigest()
        self.digest, self.studio = digest, studio
        # the person's own kernels in the studio never share a name with these
        self.name = name or f"perf_{re.sub(r'[^A-Za-z0-9_]', '_', self.path.stem)[:32]}_{digest[:8]}"
        self.build = studio.call("propose_version", name=self.name, source=self.text, gpu_type=studio.gpu)
        self.version = self.build.get("version_id")
        studio.call("plan", name=self.name, function=self.function, source=self.plan["toml"], **({"plan_name": plan_name} if plan_name else {}))
        self.warps = self.blocks = 1
        for n in self.plan["grid"]:
            self.blocks *= n
        block = 1
        for n in self.plan["block"]:
            block *= n
        self.warps = self.blocks * -(-block // 32)
        self.per_block = -(-block // 32)

    def call(self, tool, **more):
        # a long capture outlives the studio's 60-second connection but still finishes there, so asking again finds its result
        for left in (2, 1, 0):
            try:
                return self.studio.call(tool, name=self.name, function=self.function, **more)
            except cuda_studio.StudioError as err:
                if "did not answer" not in str(err) or not left:
                    raise


def attempt(f, *a, **k):
    """(reply, None) or (None, the studio's own reason)."""
    try:
        return f(*a, **k), None
    except cuda_studio.StudioError as err:
        return None, " ".join(str(err).split())


def collect(job, gpu):
    """Every reply one answer needs, and why any is absent."""
    sampled = {"cta": job.blocks // 2, "warp": 0, "count": 1}
    with ThreadPoolExecutor(5) as pool:
        run = pool.submit(attempt, job.call, "run", bench=True, gpu_type=gpu)
        timed = pool.submit(attempt, job.call, "ktime", gpu_type=gpu, summary_only=True)
        traced = pool.submit(attempt, job.call, "sass_trace", gpu_type=gpu, reads="memory", limit=1024, ring_bytes=1 << 18, max_bytes=8_000_000, warps=sampled)
        listed = pool.submit(attempt, job.call, "sass_provenance", max_bytes=8_000_000)
        marked = pool.submit(attempt, cuda_stages.capture, job, gpu, lambda text: [numbers(r) for r in waits.table(text)]) if "__mark__(" in job.text else None
        out = {"run": run.result(), "lines": listed.result(), "ktime": timed.result(), "trace": traced.result()}
        got = out["ktime"][0]
        if got:
            asked = {k: pool.submit(attempt, job.studio.call, "ktime_query", run_id=got["run_id"], sql=q, limit=2000) for k, q in QUERIES.items()}
            out["tables"] = {k: v.result() for k, v in asked.items()}
        out["stages"] = marked.result() if marked else (None, None)
    return out


def numbers(row):
    return {k: waits.number(v) if waits.number(v) is not None else v for k, v in row.items()}


def explain_replies(job, got, gpu):
    """The record's parts from the studio's replies. Pure, so the tests feed it saved ones."""
    run, why_not = got["run"]
    if run is None:
        raise cuda_studio.StudioError(why_not)
    b = run["benchmark"]
    clock = b["sm_clock_mhz"]
    mhz = clock["after"] if isinstance(clock, dict) else clock
    us, caveats = b["median_us"], []
    if isinstance(clock, dict) and abs(clock["after"] - clock["before"]) > 0.02 * clock["after"]:
        caveats.append(f"The card's clock moved from {clock['before']} to {clock['after']} MHz during the run.")
    launch = {"us": us, "mhz": mhz, "warps": job.warps, "blocks": job.blocks, "per_block": job.per_block}
    listing = (got["lines"][0] or {}).get("rows")
    listing = {int(r["idx"]): r for r in listing if "idx" in r} if isinstance(listing, list) else {}
    rows = {i: r["sass"] for i, r in listing.items()}
    account, ran, sms = None, None, []
    if got["trace"][0]:
        ran = waits.mean([waits.trace(got["trace"][0])])
        if not ran["whole"]:
            caveats.append("The traced warp ran more instructions than the trace holds, so its loops were scaled up from the part that was kept.")
    else:
        caveats.append(f"No warp could be traced, so the instructions it ran are not known. The studio said: {got['trace'][1][:220]}")
    if got["ktime"][0] and ran and all(v[0] for v in got["tables"].values()):
        t = {k: [numbers(r) for r in waits.table(v[0]["text"])] for k, v in got["tables"].items()}
        points = waits.table(got["tables"]["points"][0]["text"])
        fires = waits.table(got["tables"]["fires"][0]["text"])
        ratio = got["ktime"][0]["summary"]["key_metrics"].get("overhead_ratio")
        sms = t["sms"]
        account = waits.account(launch, {"points": points, "life": t["life"][0], "sms": sms, "ratio": ratio,
                                         "fires": {r["point"]: waits.number(r["wait"]) for r in fires},
                                         "gaps": {r["point"]: waits.number(r["gap"]) for r in fires if waits.number(r["gap"]) is not None}}, ran, gpu, rows)
        if ratio and ratio > 1.02:
            caveats.append(f"Timing the waits made a warp run {ratio:.2f} times as long. The kernel's time comes from a separate plain run, and only shares come from the timed one.")
        if not account["facts"]["whole"]:
            caveats.append(f"Waits were timed on the first {t['life'][0]['warps'] / job.warps:.0%} of the warps, so SMs that finish early can't be seen.")
    elif not got["ktime"][0]:
        caveats.append(f"The warps' waits could not be timed. The studio said: {got['ktime'][1][:220]}")
    if account is None:
        account = {"causes": {}, "unexplained": 1.0, "by_row": {}, "facts": {}}
        if ran:         # what was issued is still known
            issue = min(1.0, ran["instructions"] * job.warps / waits.CARDS[gpu]["sms"] / (waits.SCHEDULERS * us * mhz))
            account["causes"] = {k: v for k, v in (("compute", issue * ran["lanes"]), ("divergence", issue * (1 - ran["lanes"]))) if v > 0}
            account["unexplained"] = 1 - issue
    marks, refused = got.get("stages") or (None, None)
    stages, line = [], None
    if marks:
        line = cuda_stages.timeline(job.function, marks["ticks"], marks["warps"], marks["waits"], mhz, job.blocks)
        stages = cuda_stages.explain(line)
        caveats.append(f"The stages come from one warp of each of {len(marks['warps'])} blocks, in a build that notes the time at every mark"
                       + (f" and took {marks['overhead']:.2f} times as long." if marks["overhead"] else ". What the notes cost is not known."))
        if (marks["overhead"] or 1) > 1.1:
            caveats.append("The marks are so close together that noting them slowed the kernel, so the stages' shares are rough.")
        if not line.aligned:
            caveats.append("The SMs' clocks could not be lined up, so each stage's share is of the warps' own lives, and what a faster stage would save isn't known.")
        idle = cuda_stages.unfinished(marks["warps"]) if line.aligned else 0
        if not sms and line.aligned and line.complete and idle > 0:       # the other tools refused this kernel; this much is still seen
            account["causes"] = {**account["causes"], "imbalance": min(idle, account["unexplained"])}
            account["unexplained"] = max(0.0, account["unexplained"] - idle)
            account["facts"] = {**account["facts"], "late": idle}
    elif refused:
        caveats.append(f"The stages could not be timed. The studio said: {refused[:220]}")
    return {"stages": stages, "line": line, "bench": b, "launch": launch, "account": account, "ran": ran, "rows": listing, "sms": sms, "caveats": caveats}


def limit(p, gpu):
    """The least time this card needs for the bytes the traced warp's addresses make up and the instructions it ran."""
    ran, c, one = p["ran"], waits.CARDS[gpu], p["launch"]
    if not ran:
        return None
    issue = ran["instructions"] * ran["lanes"] * one["warps"] / c["sms"] / (waits.SCHEDULERS * one["mhz"])
    memory = waits.from_memory(ran["asked_read"] * one["warps"], ran["asked_written"] * one["warps"], gpu) / c["bytes_s"] * 1e6
    reason = f"reading the bytes it asks for at {c['bytes_s'] / 1e9:.0f} GB/s" if memory > issue else "issuing its instructions with every lane full on every scheduler"
    return {"value": round(min(p["bench"]["median_us"], max(issue, memory)), 3), "unit": "us", "reason": reason, "source": "modelled"}


def evidence(cause, p, gpu):
    f, ran, c = p["account"]["facts"], p["ran"], waits.CARDS[gpu]
    if cause in ("compute", "divergence"):
        return f"a traced warp ran {ran['instructions']:.0f} instructions with {ran['lanes']:.0%} of its lanes on; the schedulers were issuing {f.get('issue', 0):.0%} of the time" if f else \
            f"a traced warp ran {ran['instructions']:.0f} instructions with {ran['lanes']:.0%} of its lanes on"
    if cause in ("memory", "l1_miss"):
        return (f"a load kept a warp waiting {f.get('latency', 0):.0f} cycles on average, against about {c['latency']} on an idle card; the traced addresses make "
                f"{f['rate'] / 1e9:.0f} GB/s of the card's {c['bytes_s'] / 1e9:.0f}")
    if cause == "imbalance":
        return f"the average SM's last warp left {f['late']:.0%} of the launch before the last one"
    if cause == "occupancy":
        return f"about {f['alive']:.0f} warps were alive on an SM that holds {c['warps']}"
    if cause == "sync" and f.get("atomics"):
        return f"{f['atomics']:.0f} lanes did atomics while memory was {f['full']:.0%} busy by the traced addresses, and warps still queued"
    return "timed waits of every captured warp" if f.get("whole") else "timed waits of the captured warps"


def predicted(cause, share, p, bound):
    """New time over old if the cause went away: at worst a third of its share goes, at best the kernel reaches the machine's limit."""
    floor = min(1 - share, bound["value"] / p["bench"]["median_us"] if bound else 1.0)
    return {"low": round(max(0.9 * floor, 0.005), 3), "high": round(min(0.99, 1 - share / 3), 3)}


FILLS = 0.9                         # the least of the measured time the kernel must have run for, before the board's power is called the kernel's


def used(b) -> dict:
    """The energy of one launch: the whole board's power while launches filled the time it was read in, times one launch's time. kernelbox's sampler reads it
    (studio/kernelbox/docs/BENCH_POWER.md). The board's power is never shared over lines: nothing measured says how."""
    p, chain = b.get("power") or {}, "launches back to back for long enough to fill the card's power readings, which come 10 to 50 times a second"
    why = p.get("unavailable") or p.get("off")
    if why or not p:
        return energy.unknown("the card's own power readings, which this run doesn't have" + (f" ({why})" if why else ""))
    watts = p.get("energy_mean_w") or p.get("mean_w")
    if not watts:
        return energy.unknown(chain + ". There were too few readings here")
    if (p.get("busy") or 0) < FILLS:
        return energy.unknown(f"{chain}. The kernel ran for only {p.get('busy') or 0:.0%} of the time they cover, so their {watts:.0f} W are not its own")
    clock, notes = b.get("sm_clock_mhz"), ["It includes what the card uses when it does nothing, which wasn't measured beside it."]
    clock = clock.get("after") if isinstance(clock, dict) else clock
    if p.get("window_ms") and p["window_ms"] < 1000:
        notes.append(f"The readings cover {p['window_ms']:.0f} ms. Ask for a second or more to rely on them.")
    s = p["energy_per_launch_mj"] * 1e-3 / watts if p.get("energy_per_launch_mj") else b["median_us"] * 1e-6          # KernelScope's own runs give a launch's energy
    peak = p.get("max_w")
    return energy.of(watts * s, s, "measured", "measured", "one launch's part of the whole board's power, from the card's own readings", low=watts * min(s, b["min_us"] * 1e-6), high=watts * max(s, b["max_us"] * 1e-6),
                     peak=max(peak, watts) if peak else None, clock={"hz": clock * 1e6, "most": None, "kind": "measured"} if clock else None, throttle=p.get("throttle"), notes=notes)


def record(job, p, gpu, workload):
    a, b = p["account"], p["bench"]
    causes = sorted(a["causes"].items(), key=lambda kv: -kv[1])
    causes = [(k, v) for k, v in causes if v >= 0.0005]
    unexplained = max(0.0, 1 - sum(v for _, v in causes))
    bound, lines = limit(p, gpu), {}
    source = lambda c: "sampled" if c in ("compute", "divergence") else "measured" if c == "imbalance" else "modelled"
    for row, by in a["by_row"].items():
        stack = (p["rows"].get(row) or {}).get("stack") or []
        line = next((s["shown"] for s in stack if s.get("file", "").endswith(".cu") and s.get("shown")), None)     # `line` counts in the studio's own copy
        if line:
            for cause, share in by.items():
                lines.setdefault(line, {})[cause] = lines.get(line, {}).get(cause, 0.0) + share
    ranked = sorted(lines.items(), key=lambda kv: -sum(kv[1].values()))[:12]
    advice = [{"cause": k, "try": SAYS[k][1], "predicted": predicted(k, v, p, bound), "why": SAYS[k][2]} for k, v in causes if v >= 0.05 and SAYS.get(k, (0, None))[1]]
    one = p["launch"]
    units = []
    end = max((s["t_exit"] for s in p["sms"]), default=0)
    spans = []
    for s in p["sms"]:
        life = (s["t_exit"] - s["t_entry"]) / end if end else 0
        units.append({"id": f"SM {int(s['sm'])}", "kind": "SM", "parent": None, "busy": round(max(0.0, min(1.0, life)), 4),
                      "share": round(s["warps"] / sum(x["warps"] for x in p["sms"]), 5), "causes": [], "source": "measured"})
        spans.append({"unit": f"SM {int(s['sm'])}", "name": "blocks alive", "start": s["t_entry"] / end * b["median_us"] * 1e-6, "end": s["t_exit"] / end * b["median_us"] * 1e-6, "cause": None, "source": "measured"})
    caveats = ["NVIDIA's hardware counters were not read, so cache hit rates and how busy device memory was are not available; the split of idle time is modelled from the warps' timed waits.", *p["caveats"]]
    if spans:
        caveats.append("SM times come from the timed run and are scaled to the plain run's length.")
    if p["line"]:
        marked, more = cuda_stages.shown(p["line"], {u["id"] for u in units})
        units, spans = units + marked["units"], marked["spans"]
        caveats += more
    top = causes[0] if causes and causes[0][1] > unexplained else None
    where = next((n for n, by in ranked if top and top[0] in by and by[top[0]] == max(x.get(top[0], 0) for _, x in ranked)), None)
    if not top:
        answer = f"{job.function} takes {b['median_us']:.4g} us a launch, and more of that is unexplained ({unexplained:.0%}) than any one cause explains."
    elif top[0] == "compute":
        answer = f"{job.function} takes {b['median_us']:.4g} us a launch and spends {top[1]:.0%} of it issuing useful instructions" + (", so it is close to what the card can do." if top[1] >= 0.7 else f". The rest is led by {causes[1][1]:.0%} {SAYS[causes[1][0]][0]}." if len(causes) > 1 and causes[1][0] in SAYS else ".")
    else:
        answer = f"{job.function} takes {b['median_us']:.4g} us a launch, and {top[1]:.0%} of that is {SAYS[top[0]][0]}" + (f", more from line {where} than from any other." if where else ".")
    if p["stages"]:
        big = max(p["stages"], key=lambda r: (r["saves"] or {"low": r["share"]})["low"])
        answer += f" Its largest stage is {max(p['stages'], key=lambda r: r['share'])['name']} ({max(r['share'] for r in p['stages']):.0%} of the SMs' time)"
        answer += f"; making {big['name']} twice as fast would shorten the launch by about {big['saves']['low']:.0%} (modelled)." if big["saves"] else "."
    return {
        **({"stages": p["stages"]} if p["stages"] else {}), "format": 1, "backend": "cuda",
        "target": {"name": f"NVIDIA {gpu}", "detail": f"on Modal at {one['mhz']:.0f} MHz, built with {' '.join(job.build.get('nvcc_flags') or []) or 'default flags'}"},
        "subject": {"file": job.path.name, "function": job.function, "digest": job.digest},
        "workload": workload,
        "metric": {"name": "time a launch", "unit": "us", "value": b["median_us"], "low": b["min_us"], "high": b["max_us"], "samples": b["iters"], "source": "measured"},
        "limit": bound,
        "causes": [{"id": k, "share": round(v, 5), "source": source(k), "evidence": evidence(k, p, gpu), "detail": SAYS.get(k, (k,))[0]} for k, v in causes],
        "unexplained": round(max(0.0, 1 - sum(round(v, 5) for _, v in causes)), 5),
        "units": units, "moves": [], "spans": spans, **({"timeline": {"aligned": p["line"].aligned, "complete": p["line"].complete}} if p["line"] else {}),
        "lines": [{"file": job.path.name, "line": n, "share": round(min(1.0, sum(by.values())), 5), "source": "modelled",
                   "causes": [{"id": k, "share": round(v / sum(by.values()), 4)} for k, v in sorted(by.items(), key=lambda kv: -kv[1])]} for n, by in ranked],
        "advice": advice, "caveats": caveats, "answer": answer, "energy": used(b)}


def why(request, card):
    gpu = request.target or card
    if gpu not in waits.CARDS:
        raise ValueError(f"{gpu} isn't supported yet. There is: {', '.join(waits.CARDS)}.")
    if request.threads:
        raise ValueError("A kernel's threads are its grid and block: set grid or block as an input.")
    with cuda_studio.Studio(gpu) as studio:
        job = Launch(studio, request.path, request.function, request.inputs)
        got = collect(job, gpu)
    made = job.plan["made_up"]
    parts = explain_replies(job, got, gpu)
    if made:
        parts["caveats"].append("Nobody said how to launch it, so this was made up: " + "; ".join(made) + ".")
    return record(job, parts, gpu, {"inputs": job.plan["inputs"], "generated": bool(made)})


def prove(slow, fixed, case, card, rounds=8):
    """{ratio, low, high, samples}: the fixed kernel's time over the slow one's, taking turns on one card."""
    with cuda_studio.Studio(card) as studio:
        name = f"perf_ab_{re.sub(r'[^A-Za-z0-9_]', '_', Path(slow).stem)[:32]}_{hashlib.sha256(Path(slow).read_bytes()).hexdigest()[:8]}"
        first = Launch(studio, slow, case.get("function"), name=name, plan_name="before")      # its own name: an answer may be running on the kernel's
        second = Launch(studio, fixed, case.get("fixed_function"), name=name, plan_name="after")
        a, b = ({"function": j.function, "version_id": j.version, "plan": p} for j, p in ((first, "before"), (second, "after")))
        got = studio.call("bench_pair", name=name, a=a, b=b, bench=True, work="differs", rounds=rounds, gpu_type=card, detail="full")
    return compared(got)


def compared(got):
    a, b = got["a"], got["b"]
    a, b = a.get("benchmark", a), b.get("benchmark", b)
    ratio = b["median_us"] / a["median_us"]
    return {"ratio": ratio, "low": b["min_us"] / a["max_us"], "high": b["max_us"] / a["min_us"], "samples": min(a["iters"], b["iters"])}
