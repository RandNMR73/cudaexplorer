"""What a job's summary means: who holds up the others and why, what exchanging data costs, and what to fix first. Nothing here reads a recording.

A finding is {id, cause, title, said, ranks, share, at_most, why, try, source, sure}. `share` is of all devices' time, `at_most` of the run's length: what would go if this alone were
fixed, worked out along the longest chain, where the next slowest is already counted. It is arithmetic, not a prediction.
"""
from __future__ import annotations

import hashlib
import json
import math
import statistics
import sys
from collections import Counter, defaultdict
from pathlib import Path

HERE = Path(__file__).resolve().parent
for at in (HERE, HERE.parent / "perf"):
    if str(at) not in sys.path:
        sys.path.append(str(at))
import parts  # noqa: E402
import job_part as one  # noqa: E402

LATE = 0.02                     # a rank is late in a step when it holds the others up for this part of it
SMALL = 0.01                    # findings that could save less than this are not worth a line
SAY = {"compute": "computing", "input": "waiting for its batch", "host": "work on the host", "copy": "copying between host and device", "idle": "doing nothing that is recorded", "moving": "moving data between devices",
       "unsplit": "exchanging data, with waiting and moving not told apart"}


def span(ns) -> str:
    for unit, n in (("s", 1e9), ("ms", 1e6), ("µs", 1e3)):
        if abs(ns) >= n:
            return f"{ns / n:.3g} {unit}" if abs(ns) < 1000 * n else f"{ns / n:,.0f} {unit}"
    return f"{ns:.0f} ns"


def size(n) -> str:
    for unit, k in (("TB", 1e12), ("GB", 1e9), ("MB", 1e6), ("kB", 1e3)):
        if n >= k:
            return f"{n / k:.3g} {unit}"
    return f"{n:.0f} bytes"


def pct(x) -> str:
    return "less than 1%" if 0 < x < 0.005 else f"{x:.0%}"


def count(runs) -> int:
    return sum(n for _, n, _ in runs)


def said_ranks(ranks, most=6) -> str:
    r = sorted(ranks)
    return ", ".join(map(str, r[:most])) + (f" and {len(r) - most:,} more" if len(r) > most else "")


def share_of(d, k) -> float:
    return d[k] / d["length"] if d["length"] else 0.0


def device_split(d) -> dict:
    """A device's time in parts that add up to 1. `wait` is what is certain; more of `moving` can be waiting when some of the exchange was hidden."""
    n = d["length"] or 1
    wait = min(d["wait"], d["comm"])
    unsplit = min(d["unsplit"], d["comm"] - wait)
    return {"compute": d["compute"] / n, "wait": wait / n, "moving": (d["comm"] - wait - unsplit) / n, "unsplit": unsplit / n, "copy": d["copy"] / n, "input": d["input"] / n, "host": d["host"] / n, "idle": d["idle"] / n}


def average(job) -> dict:
    total, n = Counter(), len(job["devices"])
    for d in job["devices"]:
        for k, v in device_split(d).items():
            total[k] += v / n
    return dict(total)


# --- who is late, and why ---

def lateness(job) -> dict:
    """For each step seen in detail: whose own time was longest, and what the step could lose. Without its slowest rank a step still lasts as long as the second one's own time,
    and with the work evened out as long as the average one's: neither can be beaten by fixing only that."""
    rows, n = [], len(job["devices"])
    normal = {(x[0], x[1]): (x[2], x[3]) for x in (job.get("steady") or {}).get("usual", [])}
    chance = math.sqrt(2 * math.log(n)) + 1.5 if n >= 8 else 0.0          # the last of many healthy ranks is this many spreads behind the middle one, about, by chance alone
    for s in job["steps"]:
        if s[9] < 2:
            continue
        own, second, mean = s[6], s[8], s[5] / s[9]
        length, (usual, spread) = s[10], normal.get((s[0], s[1]), (mean, 0.0))         # the slowest rank's own step: the longest can be one that only waited
        rows.append({"loop": s[0], "step": s[1], "rank": s[7], "over_mean": own - mean, "late": own - usual > max(LATE * length, chance * spread), "length": length, "without_it": max(0, length - second), "evened": max(0, length - mean)})
    ends = innocent(job, rows)
    late = [r for r in rows if r["late"] and r["rank"] not in ends]
    who = Counter(r["rank"] for r in late)
    top = who.most_common(1)[0] if who else None
    all_of = steady_ranks(job, ends)
    if len(all_of) > 1 and late and sum(r["rank"] in all_of for r in late) >= 0.7 * len(late) and len(late) >= 0.5 * len(rows) and top[1] < 0.9 * len(late):
        return {"steps": rows, "late": len(late), "of": len(rows), "who": who.most_common(8), "pattern": "always", "all_of": all_of}
    pattern = "none" if len(late) < 0.25 * len(rows) or not late else "too few steps" if len(rows) < 3 else "always" if top[1] >= 0.7 * len(late) and top[1] >= 0.5 * len(rows) else "changes"
    return {"steps": rows, "late": len(late), "of": len(rows), "who": who.most_common(8), "pattern": pattern, "all_of": []}


def extra_work(job, rank) -> float:
    """How much more a rank did than the middle one, over the run. Doing that much less of one rank's work can't shorten the run by more. 0 when it did no more."""
    busy = lambda d: sum(d[k] for k in ("compute", "input", "host", "copy", "idle"))            # noqa: E731
    return max(0.0, busy(next(d for d in job["devices"] if d["rank"] == rank)) - statistics.median(map(busy, job["devices"])))


def steady_ranks(job, ends) -> list:
    return [r for r in (job.get("steady") or {}).get("ranks", []) if r not in ends]


def members(x) -> list:
    """The ranks of a pair or a group in `pairs`."""
    return [int(r) for r in x["who"].split(">")] if x["what"] == "pair" else list(one.ranks_in(json.loads(x["who"]))) if x["who"].startswith("[") else []


def innocent(job, rows) -> set:
    """Ranks whose steps are long only because of a slow link they are at the end of: they do no more of anything else than the rank in the middle."""
    slow = {r for x in slow_links(transfers(job)) for r in members(x)}
    usual = statistics.median(r["length"] for r in rows) if rows else 0
    busy = lambda d: sum(d[k] for k in ("compute", "input", "host", "copy")) / max(1, d["steps"])          # noqa: E731
    base = statistics.median(map(busy, job["devices"]))
    return {d["rank"] for d in job["devices"] if d["rank"] in slow and busy(d) - base <= LATE * usual}


def middle(job, k) -> float:
    return statistics.median(d[k] / max(1, d["steps"]) for d in job["devices"])


def why_late(job, rank) -> dict:
    """What a late rank spends more time in than the one in the middle, and whether it had more to do."""
    d = next(x for x in job["devices"] if x["rank"] == rank)
    n = max(1, d["steps"])
    more = {k: d[k] / n - middle(job, k) for k in ("compute", "input", "host", "copy", "idle")}
    kind = max(more, key=more.get)
    if more[kind] <= 0:
        return {"why": "unknown", "kind": None, "said": "In no kind of work does it spend more than the others, so why it is late can't be told."}
    base = middle(job, kind)
    text = f"It spends {span(d[kind] / n)} a step {SAY[kind]}, and the rank in the middle {span(base)}."
    if kind != "compute":
        return {"why": {"input": "input", "host": "host", "copy": "copy", "idle": "unknown"}[kind], "kind": kind, "said": text, "more": more[kind]}
    ratio, items = d[kind] / n / base if base else 0, [x["items"] / max(1, x["steps"]) for x in job["devices"] if x["items"] is not None]
    if d["items"] is not None and items:
        mine, usual = d["items"] / n, statistics.median(items)
        if usual and mine / usual >= 1 + 0.6 * (ratio - 1):
            return {"why": "more_work", "kind": kind, "said": f"{text} It has {mine / usual:.2f} times the items to do, which accounts for it.", "more": more[kind]}
        if usual and abs(mine / usual - 1) < 0.02:
            return {"why": "slower", "kind": kind, "said": f"{text} It has as many items as the others, so it is slower for each item: the device is slower, or its items take more work.", "more": more[kind]}
        return {"why": "both", "kind": kind, "said": f"{text} It has {mine / usual:.2f} times the items, which accounts for a part of it.", "more": more[kind]}
    rows = job["compare"].get("work", {}).get(str(rank)) or []
    if rows:
        calls = sum(r[1] for r in rows) / max(1, sum(r[2] for r in rows))
        each = sorted(r[3] / r[4] for r in rows if r[4])
        if calls > 1 + 0.6 * (ratio - 1) and calls > 1.02:
            return {"why": "more_work", "kind": kind, "said": f"{text} It runs {calls:.2f} times as many kernels as the rank in the middle.", "more": more[kind]}
        if len(each) >= 3 and abs(calls - 1) < 0.02 and each[-1] - each[0] < 0.15 * each[len(each) // 2]:
            return {"why": "slower", "kind": kind, "sure": False, "more": more[kind],
                    "said": f"{text} It runs as many kernels, and every kind of them takes about {each[len(each) // 2]:.2f} times as long. That is how a slower device looks (its clock, heat, or someone else on it), but more data in every kernel looks the same, and the recording doesn't say how much each one had."}
        if each:
            slow = max(rows, key=lambda r: (r[3] / r[4] - 1) * r[5] if r[4] else 0)
            return {"why": "more_work", "kind": kind, "sure": False, "said": f"{text} Only some kernels take longer, {slow[0][:60]} most of all ({slow[3] / slow[4]:.2f} times), so it is the work and not the whole device.", "more": more[kind]}
    return {"why": "slower or more work", "kind": kind, "said": f"{text} The recording doesn't say how much work each rank had, so a slower device and more work can't be told apart.", "more": more[kind]}


TRY = {"input": "Give this rank's input more workers, or a faster place to read from, and check that its files are no larger than the others'.",
       "host": "Look at what its host process does in a step: other programs on its cores, Python work, or cores on the far memory node.",
       "copy": "Check how it is connected (PCIe width, memory node) and what it copies that the others don't.",
       "more_work": "Share the work out evenly: the same number of items or tokens for each rank, not the same number of files.",
       "slower": "Swap its data with another rank's. If the delay goes with the data, its items take more work. If it stays, check the device: its clock, temperature and power limit, and what else runs on it.",
       "both": "Even out the items first, then check the device's clock and what else runs on it.",
       "slower or more work": "Record how many items each rank had (job/mark.py), or swap this rank's data with another's and see whether the delay moves with it.",
       "unknown": "Open its timeline for the slowest step."}


# --- exchanging data ---

RATE = {"all_reduce": lambda n: 2 * (n - 1) / n, "all_gather": lambda n: (n - 1) / n, "reduce_scatter": lambda n: (n - 1) / n, "all_to_all": lambda n: (n - 1) / n}


def group_size(who) -> int:
    return count(json.loads(who)) if who.startswith("[") else 0


def transfers(job) -> list:
    """Each group's or pair's speed, by operation and size: bytes over the time from the last arrival to the end. The bytes on the wire of a collective are those of the best known way
    (a ring, or anything as good), so its speed is modelled in that part."""
    rows = []
    for p in job["pairs"]:
        t, n = p["moving"], 2 if p["what"] == "pair" else group_size(p["who"])
        if not p["bytes"] or not t["count"] or not t["total"]:
            continue
        wire = p["bytes"] * (RATE.get(p["op"], lambda n: 1)(n) if n else 1)
        lo, hi = parts.quantile(t, 0.5)
        limit = (job["limits"].get(p["link"]) or {}).get("bytes_per_second")
        rows.append({**{k: p[k] for k in ("what", "who", "op", "bytes", "link")}, "count": t["count"], "ranks": n, "speed": wire * 1e9 / max(1, (lo + hi) / 2), "limit": limit, "seconds": t["total"] / 1e9, "wire": wire})
    return rows


def slow_links(rows) -> list:
    """Groups or pairs clearly slower than others that did the same."""
    alike, out = defaultdict(list), []
    for r in rows:
        alike[r["what"], r["op"], r["bytes"], r["link"], r["ranks"]].append(r)
    for same in alike.values():
        if len(same) < 3:
            continue
        usual = statistics.median(r["speed"] for r in same)
        out += [{**r, "usual": usual, "alike": len(same)} for r in same if r["count"] >= 4 and r["speed"] < 0.6 * usual]
    return sorted(out, key=lambda r: r["speed"] / r["usual"])


def by_operation(job) -> list:
    """Time in exchanges by operation, size and link, split into moving and waiting."""
    out = []
    for o in job["ops"]:
        g = lambda k: o[k]["total"] if o[k] else 0          # noqa: B023,E731
        out.append({"op": o["op"], "bytes": o["bytes"], "link": o["link"], "count": o["time"]["count"], "time": g("time"), "moving": g("moving"), "waiting": g("waiting"), "unsplit": g("unsplit"),
                    "hidden": 1 - g("exposed") / g("time") if g("time") else 0.0, "p99": parts.quantile(o["time"], 0.99)[1]})
    return out


def overlap(job) -> dict:
    """How much exchanging went on behind computing, and what hiding the rest could save."""
    hidden, comm = sum(d["hidden"] for d in job["devices"]), sum(d["comm"] for d in job["devices"])
    c = job["chain"]
    moving = c["kinds"].get("moving", 0)
    room = max(0, c["kinds"].get("compute", 0) - (hidden / len(job["devices"])))         # only so much computing is left to hide it behind
    wall = c["wall"] or 1
    return {"hidden": hidden / (hidden + comm) if hidden + comm else None, "moving": moving / wall, "at_most": min(moving, room) / wall}


def efficiency(job) -> dict:
    """Load balance and communication, the factors of the POP project: they need no run on one device. Their product is the part of all devices' time spent computing."""
    c, wall = [d["compute"] for d in job["devices"]], max(d["length"] for d in job["devices"])
    if not wall or not max(c):
        return {}
    return {"balance": statistics.fmean(c) / max(c), "communication": max(c) / wall, "parallel": statistics.fmean(c) / wall}


# --- the findings ---

def findings(job) -> list:
    wall, chain, d = job["chain"]["wall"] or 1, job["chain"], job["devices"]
    avg, late, out = average(job), lateness(job), []
    saves = dict(chain["saves"])
    # What the steps seen in detail lose stands for all steps, and is a part of the run and not of the steps
    longer = (sum(r["length"] for r in late["steps"]) or 1) * (sum(s[3] for s in job["steps"]) or 1) / (sum(s[3] for s in job["steps"] if s[9]) or 1) / wall
    length = (sum(r["length"] for r in late["steps"]) or 1) / longer
    without = lambda rank: sum(r["without_it"] for r in late["steps"] if r["rank"] == rank) / length           # noqa: E731
    missing = count(job["missing"])
    who = late["who"][0][0] if late["pattern"] == "always" else None
    by_chain = chain["saves"][0][0] if chain["saves"] else None
    if who is None and by_chain is not None and saves[by_chain] > LATE * wall and saves[by_chain] > 0.6 * sum(saves.values()) and late["pattern"] != "changes" and len(late["steps"]) >= 3:
        who = by_chain                                      # late in the exchanges, though its steps are not the longest: a stage of a pipeline
    links = slow_links(transfers(job))
    if missing:
        out.append({"id": "missing", "cause": None, "title": f"{missing:,} of {job['world']:,} ranks {'is' if missing == 1 else 'are'} missing", "ranks": [], "share": None, "at_most": None, "why": None, "source": job["source"], "sure": True,
                    "said": f"There is no recording of rank{'s' if missing > 1 else ''} {said_ranks(one.ranks_in(job['missing']))}. If {'one of them' if missing > 1 else 'it'} was the last to arrive, that can't be seen: the time it cost looks like moving data here.",
                    "try": "Record those ranks too. Look first at their machines: a rank that died or was stopped writes no recording."})
    if late["all_of"]:
        out.append(several(job, late, avg, missing, longer))
        who = None
    ends = {r for x in links for r in members(x)}
    w = why_late(job, who) if who is not None else None
    if who is not None and who in ends and w.get("more", 0) < 0.3 * without(who) * length / len(late["steps"]):
        who = None                                          # it does no more than the others: its link is the reason
    gain = 0 if who is None else min(saves.get(who, 0) / wall, without(who) or 1.0, extra_work(job, who) / wall or 1.0)
    if who is not None and gain >= SMALL:
        x = next(x for x in d if x["rank"] == who)
        steps = next((n for r, n in late["who"] if r == who), 0)
        often = f"in {steps} of {late['of']} steps" if steps else f"in {x['held']:,} exchanges"
        out.append({"id": "late", "cause": "imbalance", "title": f"Rank {who} holds up the others", "ranks": [who], "share": avg["wait"], "at_most": gain, "why": w["why"], "source": "recorded", "sure": w.get("sure", True) and not missing,
                    "said": f"Rank {who}{place(x)} is the last to arrive {often}, and it is the same one throughout. {w['said']} The others wait for it for {pct(sum(y['caused'] for y in d if y['rank'] == who) / sum(y['length'] for y in d))} of all devices' time."
                            + (" A missing rank could be later still." if missing else ""), "try": TRY[w["why"]]})
    elif not late["all_of"] and (late["pattern"] in ("changes", "too few steps") or avg["wait"] > 2 * LATE):
        gain = max(sum(r["evened"] for r in late["steps"]), sum(r["without_it"] for r in late["steps"])) / length
        if gain >= SMALL and not (ends and {r for r, _ in late["who"]} <= ends):          # the ranks at the ends of a slow link are late because of it
            top = ", ".join(f"rank {r} ({n})" for r, n in late["who"][:4])
            out.append({"id": "uneven", "cause": "imbalance", "title": "A different rank is late each time" if late["pattern"] == "changes" else "The ranks don't arrive together", "ranks": [r for r, _ in late["who"][:4]], "share": avg["wait"], "at_most": gain, "why": "changes", "source": "recorded",
                        "sure": not missing and late["pattern"] == "changes", "said": (f"In {late['late']} of {late['of']} steps a rank is late, most often {top}. " if top else "") + f"So no one device is to blame: the work differs from step to step, or something disturbs one at a time. Waiting is {pct(avg['wait'])} of all devices' time.",
                        "try": "Even out the work inside each step (sort or pack by length), and look at what is special about the slowest step. Asynchronous or less frequent exchanges also hide it."})
    for x in links[:3]:
        a = f"The link from {x['who'].replace('>', ' to ')}" if x["what"] == "pair" else f"The group of rank {json.loads(x['who'])[0][0]}"
        lost = x["seconds"] * 1e9 * (1 - x["speed"] / x["usual"]) / wall
        out.append({"id": "link", "cause": "network" if x["link"] == "between machines" else "transfer", "title": f"{a} is slow", "ranks": [int(r) for r in x["who"].split(">")] if x["what"] == "pair" else [], "link": x["who"], "share": None, "at_most": min(1.0, lost), "why": "link", "source": "recorded", "sure": True,
                    "said": f"{a} moves {size(x['speed'])} a second, and the {x['alike'] - 1} others that do the same move {size(x['usual'])}" + (f" (the link can do {size(x['limit'])})" if x["limit"] else "") + ".",
                    "try": "Check that link: its width and speed, errors that make it send again, and whether other traffic shares it. On NVIDIA: nvidia-smi nvlink -s and -e, or ibstat."})
    o = overlap(job)
    o["at_most"] = max(0.0, o["at_most"] - sum(f["at_most"] for f in out if f["id"] == "link"))         # what a slow link adds is that finding's
    if o["moving"] >= SMALL:
        top = max(by_operation(job), key=lambda x: x["moving"], default=None)
        out.append({"id": "overlap", "cause": "network" if any(x["link"] == "between machines" for x in job["ops"]) else "transfer", "title": "Data moves while nothing is computed", "ranks": [], "share": avg["moving"], "at_most": o["at_most"], "why": None, "source": "recorded", "sure": not missing,
                    "said": f"{pct(o['moving'])} of the run is spent moving data with no computing behind it" + (f", most of it in {top['op'].replace('_', '-')} of {size(top['bytes'])}" if top and top["bytes"] else "") + f". {pct(o['hidden'])} of all exchanging is already hidden behind computing." + (" A part of it can be waiting for a missing rank." if missing else ""),
                    "try": "Start each exchange as soon as its data is ready and compute something else meanwhile, send less (gradient accumulation, compression, a smaller type), or join many small exchanges into one."})
    for k, cause, title, fix in (("input", "waiting", "The devices wait for their batches", "Load and prepare the next batch while this one is computed: more workers, prefetching, or preparing on the device."),
                                 ("host", "overhead", "The devices wait for the host", "Give the device more work at a time, compile the loop, or take Python work out of it. Open one rank's own recording to see which calls."),
                                 ("copy", "transfer", "The devices wait for copies from the host", "Use pinned memory and copies that don't block, or keep the data on the device.")):
        n = chain["kinds"].get(k, 0) / wall
        if any(f["id"] == "late" and f["why"] == k for f in out):             # the late rank's part of it is that finding's
            n -= sum(x[2] for x in chain["by"] if x[0] == who and x[1] == k) / wall
        if n >= SMALL:
            out.append({"id": k, "cause": cause, "title": title, "ranks": [], "share": avg[k], "at_most": n, "why": k, "source": "recorded", "sure": True, "said": f"On the chain that sets the run's length {pct(n)} is {SAY[k]}, and {pct(avg[k])} of all devices' time.", "try": fix})
    n = chain["kinds"].get("idle", 0) / wall
    if n >= 0.05:
        out.append({"id": "idle", "cause": None, "title": "Devices stand still for a reason the recordings don't show", "ranks": [], "share": avg["idle"], "at_most": n, "why": "unknown", "source": "recorded", "sure": True,
                    "said": f"{pct(n)} of the chain is time in which nothing was recorded, neither on the device nor on its host.", "try": "Record the host too (Python functions, system calls), or look at one rank with: python3 explorer.py why --on cpu --run"})
    a, b = [f for f in out if f["at_most"] is None], sorted((f for f in out if f["at_most"] is not None and f["at_most"] >= SMALL), key=lambda f: -f["at_most"])
    return a + b


def several(job, late, avg, missing, longer) -> dict:
    """The finding for ranks that are slow together."""
    caused = {x["rank"]: x["caused"] for x in job["devices"]}
    ranks = sorted(late["all_of"], key=lambda r: (-caused.get(r, 0), r))          # the one the others waited for longest is explained first
    of = [x for x in job["devices"] if x["rank"] in set(ranks)]
    whys = [why_late(job, r) for r in ranks[:16]]
    w = whys[0] if len({x["why"] for x in whys}) == 1 else {"why": "unknown", "said": "They are not late for the same reason: " + ", ".join(f"rank {r}: {x['why'].replace('_', ' ')}" for r, x in list(zip(ranks, whys))[:4]) + ".", "sure": False}
    hosts = {x["node"] for x in of}
    host = of[0]["node"] if len(hosts) == 1 and of[0]["node"] and len(of) > 1 and len({x["node"] for x in job["devices"]}) > 1 else None
    whole = host and len(of) == sum(x["node"] == host for x in job["devices"])
    title = f"All {len(of)} ranks on {host} hold up the others" if whole else f"Ranks {said_ranks(sorted(ranks))} hold up the others"
    return {"id": "late", "cause": "imbalance", "title": title, "ranks": sorted(ranks), "worst": ranks[0], "share": avg["wait"], "at_most": min(1.0, job["steady"]["without"] * longer), "why": w["why"], "source": "recorded", "sure": w.get("sure", True) and not missing,
            "said": f"These {len(of)} of {job['n']:,} ranks take longer than the one in the middle in nearly every step, and the last to arrive is one of them in most. Rank {ranks[0]}: {w['said']}"
                    + (f" They are all on {host}, so look for what those have in common there." if host else "") + (" A missing rank could be later still." if missing else ""), "try": ("Check that machine: its power and cooling, its processors' clocks, and what else runs on it. " if whole else "") + TRY[w["why"]]}


def place(x) -> str:
    said = [y for y in (x["device"], f"on {x['node']}" if x["node"] else None) if y]
    return f" ({' '.join(said)})" if said else ""


def remarks(job) -> list:
    """What isn't slow but matters: memory, matching, clocks, and what was left out."""
    out, d = [], job["devices"]
    if job["made_up"]:
        out.append("These recordings are MADE UP, for testing. No machine did this.")
    mem = [(x["memory"]["peak"], x["rank"], x["memory"]["total"]) for x in d if x["memory"]]
    if len(mem) > 1:
        usual, (most, r, total) = statistics.median(m[0] for m in mem), max(mem)
        if most > 1.2 * usual:
            out.append(f"Memory is uneven: rank {r} uses {size(most)} at its peak, and the one in the middle {size(usual)}." + (f" It has {size(total)}." if total else ""))
    far = [x for x in d if x["remote"] is not None]
    if far and max(x["remote"] for x in far) > 0.1:
        x = max(far, key=lambda x: x["remote"])
        out.append(f"Rank {x['rank']} has {pct(x['remote'])} of its pages on another memory node than its threads. Start it with its own node: numactl --cpunodebind=N --membind=N.")
    if job["odd"]:
        out.append(f"{job['odd']:,} times a rank's exchange doesn't match the others' in operation or size. Those are in no split of waiting and moving: the ranks may have taken different paths, or one began recording later.")
    if job["alone"]:
        out.append(f"{job['alone']:,} exchanges were seen by one rank only.")
    c = job["clock"]
    if c["alone"]:
        out.append(f"{c['alone']:,} clocks can't be tied to the others, because no exchange connects them. Times there are not compared with other ranks'.")
    if c["clocks"] > 1 and c["error"] is not None:
        out.append(f"The {c['clocks']:,} clocks are aligned to within {span(c['error'])} at worst. Moments closer than that are not put in order."
                   + (f" The ends of shared exchanges agree to {span(c['scatter'])}, so the real error is likely smaller; a barrier in every step would prove it." if c["scatter"] is not None and c["scatter"] < 0.1 * c["error"] else "") + (f" They were up to {span(c['largest_offset'])} apart" + (f" and drifted by up to {c['largest_drift'] * 1e6:.0f} µs a second." if c["largest_drift"] else ".") if c["largest_offset"] > c["error"] else ""))
    if c["contradictions"]:
        out.append(f"Some clocks contradict each other by {span(c['contradictions'])}: a rank seems to leave an exchange before the last one came. That is counted in the error.")
    if job["level"] != [1, 1]:
        k, j = job["level"]
        out.append(f"Exchanges are kept one by one for every {k}th step" + (f", and there for every {j}th exchange" if j > 1 else "") + ". Waiting is worked out from those and stands for the others. Sums of time and bytes use everything.")
    if job["steps_from"] == ["counted"]:
        out.append("The recordings don't number their steps, so these were counted.")
    slack = 1 - job["chain"]["length"] / (job["chain"]["wall"] or 1)
    if abs(slack) > 0.02:
        out.append(f"The longest chain covers {1 - slack:.0%} of the run, not all of it, so what could be saved is less certain by that much.")
    more = sum(max(0, min(x["maybe"], x["comm"]) - x["wait"]) for x in d) / (sum(x["length"] for x in d) or 1)
    if more > 0.02:
        out.append(f"Up to {pct(more)} more of the time could be waiting: those exchanges ran partly behind computing, and which part was hidden can't be told.")
    out.append("Computing isn't judged here: a device that runs kernels all the time can still be slow. Explain one rank's own recording for that.")
    return out + job["problems"] + job["notes"]


def headline(job, found=None) -> str:
    found = findings(job) if found is None else found
    n, kinds = job["n"], job["kinds"]
    what = {"gpu": "GPUs", "tpu": "TPU chips", "cpu": "processes"}.get(kinds[0], "devices") if len(kinds) == 1 else "devices"
    avg = average(job)
    real = [f for f in found if f["at_most"] is not None]
    said = f"{n:,} {what}" + (f" on {job['hosts']:,} machines" if (job["hosts"] or 1) > 1 else "") + f", computing {pct(avg['compute'])} of the time. "
    lost = [f"{pct(avg[k])} {w}" for k, w in (("wait", "waiting for a late rank"), ("moving", "moving data"), ("input", "waiting for batches"), ("host", "on the host's work"), ("unsplit", "exchanging data")) if avg[k] >= 0.02]
    said += f"The rest: {', '.join(lost)}. " if lost else ""
    if not real:
        return said + "Nothing between the devices stands out." + (f" {found[0]['title']}." if found else "")
    f = real[0]
    return said + (f"{found[0]['title']}. " if found[0] is not f else "") + f"Fix first: {f['title'][0].lower() if not f['title'].startswith('Rank') else 'R'}{f['title'][1:]}. That could save at most {pct(f['at_most'])} of the run." + ("" if f["sure"] else " This one isn't certain: see why below.")


def to_record(job, name, digest) -> dict:
    """The job as a record like any other (perf/FORMAT.md), so that `next`, the history, the pages and the agent tools take it."""
    avg, found, d = average(job), findings(job), job["devices"]
    wide = any(o["link"] == "between machines" for o in job["ops"])
    kinds = [("imbalance", ("wait",), "waiting for the last rank"), ("network" if wide else "transfer", ("moving", "unsplit") if wide else ("moving", "unsplit", "copy"), "moving data between devices"), ("waiting", ("input",), "the next batch"), ("overhead", ("host",), "the host's work while the device waits")]
    kinds += [("transfer", ("copy",), "copies between host and device")] if wide else []
    causes = []
    ends = innocent(job, lateness(job)["steps"])
    behind = min(avg["wait"], sum(x["caused"] for x in d if x["rank"] in ends) / (sum(x["length"] for x in d) or 1))        # waiting for ranks that a slow link held up is the link's
    for i, (ident, of, detail) in enumerate(kinds):
        share = sum(avg[k] for k in of) + (-behind if i == 0 else behind if i == 1 else 0)
        detail += ", and waiting behind a slow link" if i == 1 and behind > 0.0005 else ""
        if share > 0.0005:
            f = next((f for f in found if f["cause"] == ident), None)
            causes.append({"id": ident, "share": min(1.0, share), "source": "recorded", "detail": detail, "evidence": f["said"] if f else f"{pct(share)} of all devices' time, added up over {job['n']:,} ranks"})
    causes.sort(key=lambda c: -c["share"])
    lengths = sorted(s[3] / s[2] / 1e9 for s in job["steps"])
    source = "recorded"
    # units: the devices that matter, when there are too many for a list
    show = {x["rank"] for x in d} if len(d) <= 64 else {r for f in found for r in f["ranks"]} | {x["rank"] for x in sorted(d, key=lambda x: -x["caused"])[:24]} | {x["rank"] for x in sorted(d, key=lambda x: -x["wait"])[:24]}
    units, hosts, whole = [], [], sum(x["length"] for x in d) or 1
    rows = [x for x in d if x["rank"] in show]
    for x in rows:
        h = x["node"]
        if h and h not in hosts:
            hosts.append(h)
            mine = [y for y in d if y["node"] == h]
            units.append({"id": h, "kind": "machine", "parent": None, "busy": sum(share_of(y, "compute") for y in mine) / len(mine), "share": sum(y["length"] for y in mine) / whole, "causes": [], "source": source})
    for x in rows:
        s = device_split(x)
        mine = {"imbalance": s["wait"], "network" if wide else "transfer": s["moving"] + s["unsplit"] + (0 if wide else s["copy"]), "waiting": s["input"], "overhead": s["host"]}
        units.append({"id": f"rank {x['rank']}", "kind": x["kind"], "parent": x["node"] or None, "busy": min(1.0, s["compute"]), "share": x["length"] / whole, "causes": [{"id": k, "share": min(1.0, v)} for k, v in mine.items() if v > 0.0005], "source": source})
    moves = []
    for t in sorted((t for t in transfers(job) if t["what"] == "pair"), key=lambda t: -t["bytes"] * t["count"]):
        a, b = (f"rank {r}" for r in t["who"].split(">"))
        if {a, b} <= {u["id"] for u in units} and len(moves) < 64:
            moves.append({"from": a, "to": b, "bytes": t["bytes"] * t["count"], "busy": min(1.0, t["seconds"] * 1e9 / (job["chain"]["wall"] or 1)), "limit": t["limit"], "source": source})
    when, spans = job.get("when") or {}, []
    known = [p for r in when.get("ranks", []) for p in r["pieces"] if None not in p[1:3]]
    zero = min((p[1] for p in known), default=0)
    ids = {u["id"] for u in units}
    for r in when.get("ranks", []):
        if f"rank {r['rank']}" in ids and all(None not in p[1:3] for p in r["pieces"]):
            end = 0
            for p in r["pieces"]:
                a, b = max(end, p[1] - zero), p[2] - zero
                if b > a:
                    spans.append({"unit": f"rank {r['rank']}", "name": p[3].replace("_", "-") if p[0] == "comm" else "between exchanges", "start": a / 1e9, "end": b / 1e9, "cause": ("network" if wide else "transfer") if p[0] == "comm" else None, "source": source})
                    end = b
    operations = [{"name": o["op"].replace("_", "-"), "unit": None, "with": o["link"], "cause": "network" if o["link"] == "between machines" else "transfer", "count": o["time"]["count"], "failed": 0,
                   "seconds": {"total": o["time"]["total"] / 1e9, "median": min(statistics.fmean(parts.quantile(o["time"], 0.5)), o["time"]["max"]) / 1e9, "p99": None, "longest": o["time"]["max"] / 1e9}, "blocking": None, "bytes": o["bytes"] * o["time"]["count"], "file": None, "line": None, "source": source} for o in job["ops"][:24]]
    own = [s[5] / s[9] / 1e9 for s in job["steps"] if s[9]]
    value = statistics.median(lengths)
    explained = sum(c["share"] for c in causes)
    if explained > 1:
        for c in causes:
            c["share"] /= explained
    return {"format": 1, "backend": "manydevices", "target": {"name": (job["machines"] or ["devices of a kind the recordings don't name"])[0], "detail": f"{job['n']:,} ranks" + (f" on {job['hosts']:,} machine{'s' if job['hosts'] > 1 else ''}" if job["hosts"] else "") + f", recorded with {' and '.join(job['tools'])}" + (". MADE UP, for testing" if job["made_up"] else "")},
            "subject": {"file": name, "function": "", "digest": digest}, "workload": {"inputs": {"ranks": job["world"], "steps": len(job["steps"])}, "generated": job["made_up"]},
            "metric": {"name": "time for one step", "unit": "s", "value": value, "low": lengths[0], "high": lengths[-1], "samples": len(lengths), "source": source},
            "limit": {"value": min(value, statistics.fmean(own) * efficiency(job).get("balance", 1) if own else value), "unit": "s", "source": "modelled", "reason": "the same work shared out evenly, with nobody waiting; exchanges take as long as now"} if own else None,
            "rest": "Computing on the devices. A job's recordings don't say what limits it: explain one rank's own recording for that.", "causes": causes, "unexplained": max(0.0, 1 - sum(c["share"] for c in causes)), "units": units, "moves": moves, "spans": spans[:20000], "timeline": {"aligned": bool(spans), "complete": False}, "lines": [], "operations": operations,
            "advice": [{"cause": f["cause"], "try": f"{f['title']}. {f['try']}", "predicted": None, "at_most": min(1.0, f["at_most"]), "chain": True, "why": f["said"]} for f in found if f["cause"] and f["at_most"] is not None],
            "caveats": [f["said"] for f in found if f["at_most"] is None] + remarks(job), "answer": headline(job, found)}


def digest_of(paths) -> str:
    h = hashlib.sha256()
    for p in sorted(paths):
        s = Path(p).stat()
        h.update(f"{Path(p).name} {s.st_size} {s.st_mtime_ns}\n".encode())
    return h.hexdigest()[:16]
