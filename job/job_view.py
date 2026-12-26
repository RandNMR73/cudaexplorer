"""A job's answer in a small shape, for the command, the agent tool and the page. Text and data say the same."""
from __future__ import annotations

import statistics
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.append(str(HERE))
import job_answer as answer  # noqa: E402
from job_answer import SAY, pct, size, span  # noqa: E402

SPLIT = ("compute", "wait", "moving", "unsplit", "copy", "input", "host", "idle")
NAMES = {"compute": "computing", "wait": "waiting for a late rank", "moving": "moving data between devices", "unsplit": "exchanging data, not split further", "copy": "copies to and from the host", "input": "waiting for a batch", "host": "the host's work", "idle": "nothing recorded"}


def small(job, most=8) -> dict:
    """The answer, short enough for an agent: under about 6,000 characters whatever the size of the job."""
    found, late, d = answer.findings(job), answer.lateness(job), job["devices"]
    worst = sorted(d, key=lambda x: (-x["caused"], x["rank"]))[:most]
    ops, rows = answer.by_operation(job), answer.transfers(job)
    chain = job["chain"]
    wall = chain["wall"] or 1
    return {"answer": answer.headline(job, found), "made_up": job["made_up"], "ranks": job["n"], "world": job["world"], "machines": job["hosts"], "steps": len(job["steps"]), "seconds": chain["wall"] / 1e9, "recorded_with": job["tools"],
            "findings": [{**{k: f[k] for k in ("title", "said", "at_most", "try", "sure", "source")}, "ranks": f["ranks"][:most]} for f in found],
            "time": {k: round(v, 4) for k, v in answer.average(job).items()},
            "late": {"pattern": late["pattern"], "steps_late": late["late"], "steps_seen": late["of"], "who": [{"rank": r, "steps": n} for r, n in late["who"][:most]]},
            "hold_up_others": [{"rank": x["rank"], "host": x["node"], "device": x["device"], "others_waited_s": x["caused"] / 1e9, "computing": round(answer.share_of(x, "compute"), 4)} for x in worst if x["caused"]],
            "exchanges": [{**{k: o[k] for k in ("op", "bytes", "link", "count")}, "moving_s": o["moving"] / 1e9, "waiting_s": o["waiting"] / 1e9, "not_split_s": o["unsplit"] / 1e9, "hidden_behind_computing": round(o["hidden"], 3), "speed": speed_of(rows, o)} for o in ops[:most]],
            "slow_links": [{"who": x["who"], "op": x["op"], "bytes_per_second": x["speed"], "others": x["usual"], "limit": x["limit"]} for x in answer.slow_links(rows)[:most]],
            "chain": {"covers": round(chain["length"] / wall, 4), "ranks": chain["ranks"], "time": {k: round(v / wall, 4) for k, v in sorted(chain["kinds"].items(), key=lambda x: -x[1])}, "saves_at_most": [{"rank": r, "share": round(n / wall, 4)} for r, n in chain["saves"][:most]]},
            "efficiency": {k: round(v, 4) for k, v in answer.efficiency(job).items()}, "clock_error_s": None if job["clock"]["error"] is None else job["clock"]["error"] / 1e9, "keep_in_mind": answer.remarks(job)[:14]}


def speed_of(rows, o):
    """The usual speed of an operation of one size over one kind of link, and the link's limit when somebody gave it."""
    same = [r for r in rows if (r["op"], r["bytes"], r["link"]) == (o["op"], o["bytes"], o["link"]) or o["op"] == "send" and (r["op"], r["bytes"], r["link"]) == ("recv", o["bytes"], o["link"])]
    if not same:
        return None
    return {"bytes_per_second": statistics.median(r["speed"] for r in same), "limit": same[0]["limit"], "source": "recorded" if same[0]["what"] == "pair" else "modelled: the recorded time, and the bytes of the best known way to do it"}


def show(job, name="") -> str:
    s, found = small(job), answer.findings(job)
    out = [s["answer"], "", f"  {name}{': ' if name else ''}{s['ranks']:,} of {s['world']:,} ranks, {s['steps']:,} steps, {span(job['chain']['wall'])}, recorded with {' and '.join(s['recorded_with'])}" + (" (MADE UP, for testing)" if s["made_up"] else "")]
    if found:
        out += ["", "  What to fix first ('at most' is worked out along the longest chain; it is no prediction)"]
        for f in found:
            out.append(f"    {'' if f['at_most'] is None else 'at most ' + pct(f['at_most'])}{'' if f['sure'] else ' (not certain)'}  {f['title']}")
            out += [f"        {f['said']}", f"        Try: {f['try']}"]
    out += ["", "  Where all devices' time went"] + [f"    {v:>6.1%}  {NAMES[k]}" for k, v in sorted(s["time"].items(), key=lambda x: -x[1]) if v >= 0.0005]
    e = s["efficiency"]
    if e:
        out.append(f"    {e['parallel']:.0%} parallel efficiency = {e['balance']:.0%} load balance x {e['communication']:.0%} communication")
    if s["hold_up_others"]:
        out += ["", "  Who the others waited for (all their waiting added up)"] + [f"    {span(x['others_waited_s'] * 1e9):>8}  rank {x['rank']}" + (f", {x['device']}" if x["device"] else "") + (f" on {x['host']}" if x["host"] else "") for x in s["hold_up_others"]]
    if s["exchanges"]:
        out += ["", f"  {'Exchange':<16}{'size':>9}{'times':>9}{'moving':>10}{'waiting':>10}{'not split':>11}{'hidden':>8}   usual speed"]
        for o in s["exchanges"]:
            v = o["speed"]
            out.append(f"  {o['op'].replace('_', '-'):<16}{size(o['bytes']):>9}{o['count']:>9,}{span(o['moving_s'] * 1e9):>10}{span(o['waiting_s'] * 1e9):>10}{span(o['not_split_s'] * 1e9):>11}{o['hidden_behind_computing']:>8.0%}   "
                       + (f"{size(v['bytes_per_second'])}/s" + (f" of {size(v['limit'])}/s" if v["limit"] else "") if v else "-") + f", {o['link']}")
    c = s["chain"]
    out += ["", f"  The longest chain runs through {c['ranks']:,} rank{'s' if c['ranks'] != 1 else ''}: " + ", ".join(f"{pct(v)} {SAY.get(k, k)}" for k, v in c["time"].items() if v >= 0.005)]
    return "\n".join([*out, "", "  Keep in mind", *(f"    - {x}" for x in s["keep_in_mind"])])


# --- one job at several sizes ---

def curve(jobs) -> dict:
    """The same job on 1 to N devices, from their summaries. Speed is items a second when every rank says its items, and steps a second when not: then the work of a step must be the same at
    every size. A law is fitted from 4 sizes on, and never used beyond twice the largest."""
    pts, made, items = [], any(j["made_up"] for j in jobs), all(all(d["items"] for d in j["devices"]) for j in jobs)
    for j in sorted(jobs, key=lambda j: j["world"]):
        t = sorted(s[3] / s[2] / 1e9 for s in j["steps"][1:] or j["steps"])               # the first step also warms up
        if not t:
            raise ValueError("One of these jobs has no steps, so its speed can't be told.")
        q = lambda p: t[min(len(t) - 1, int(p * len(t)))]           # noqa: B023,E731
        per = sum(d["items"] for d in j["devices"]) / max(1, max(d["steps"] for d in j["devices"])) if items else 1
        a = answer.average(j)
        pts.append({"n": j["world"], "missing": j["world"] - j["n"], "seconds": {"value": q(0.5), "low": q(0.1), "high": q(0.9), "samples": len(t), "source": "recorded"}, "work": per, "speed": per / q(0.5),
                    "factors": answer.efficiency(j), "lost": sorted(({"id": k, "share": round(a[k], 4), "source": "recorded", "evidence": NAMES[k]} for k in SPLIT if k != "compute" and a[k] > 0.005), key=lambda x: -x["share"])})
    if len({p["n"] for p in pts}) != len(pts) or len(pts) < 2:
        raise ValueError("Give the same job at two or more different sizes, one summary of each.")
    base = pts[0]
    for p in pts:
        up = p["speed"] / base["speed"] * base["n"]
        lo, hi = base["seconds"]["low"] / p["seconds"]["high"] * p["work"] / base["work"] * base["n"], base["seconds"]["high"] / p["seconds"]["low"] * p["work"] / base["work"] * base["n"]
        p["speedup"], p["efficiency"] = {"value": up, "low": lo, "high": hi}, up / p["n"]
    fit = usl([(p["n"] / base["n"], p["speedup"]["value"] / base["n"]) for p in pts]) if len(pts) >= 4 else None
    grew = max(pts[-1]["lost"], key=lambda x: x["share"] - next((y["share"] for y in base["lost"] if y["id"] == x["id"]), 0), default=None)
    return {"over": "devices", "work": "per_n" if items and pts[-1]["work"] > 1.5 * base["work"] else "fixed", "from": base["n"], "made_up": made, "speed_in": "items a second" if items else "steps a second", "points": pts, "fit": fit, "stops": [],
            "answer": f"From {base['n']} to {pts[-1]['n']} devices it gets {pts[-1]['speedup']['value'] / base['n']:.2f} times as fast, which is {pct(pts[-1]['efficiency'])} of what the added devices could give."
                      + (f" What grew most is {NAMES[grew['id']]}, {pct(grew['share'])} of all devices' time at {pts[-1]['n']}." if grew else "") + (law_said(fit, base["n"], pts[-1]["n"]) if fit else " With 4 sizes or more a law could say where it stops.")}


def usl(points):
    """Gunther's universal scalability law, speedup(n) = n / (1 + s (n - 1) + k n (n - 1)), by least squares on n / speedup - 1, which is linear in s and k. Neither may be negative."""
    rows = [(n - 1, n * (n - 1), n / up - 1) for n, up in points if n > 1 and up > 0]
    aa, ab, bb = sum(a * a for a, _, _ in rows), sum(a * b for a, b, _ in rows), sum(b * b for _, b, _ in rows)
    ay, by = sum(a * y for a, _, y in rows), sum(b * y for _, b, y in rows)
    det = aa * bb - ab * ab
    s, k = ((ay * bb - by * ab) / det, (by * aa - ay * ab) / det) if det > 1e-12 * aa * bb else (ay / aa, 0.0)
    if k < 0:
        s, k = max(0.0, ay / aa), 0.0
    elif s < 0:
        s, k = 0.0, max(0.0, by / bb)
    return {"law": "usl", "serial": s, "crosstalk": k, "best_n": ((1 - s) / k) ** 0.5 if k > 1e-12 and s < 1 else None, "source": "modelled", "points": len(points)}


def law_said(fit, base, most) -> str:
    best = fit["best_n"] and fit["best_n"] * base
    if best and best < 2 * most:
        return f" By the scalability law fitted to these sizes (modelled) it is fastest at about {best:.0f} devices, and slower with more."
    n = 2 * most / base
    up = n / (1 + fit["serial"] * (n - 1) + fit["crosstalk"] * n * (n - 1))
    return f" By the scalability law fitted to these sizes (modelled) {2 * most} devices would keep {pct(up / n)} of their speed."


def show_curve(c) -> str:
    out = [c["answer"] + (" (MADE UP, for testing)" if c["made_up"] else ""), "", f"  {'devices':>8}{'a step':>10}{'speedup':>9}{'range':>14}{'efficiency':>12}   lost most to"]
    for p in c["points"]:
        u = p["speedup"]
        out.append(f"  {p['n']:>8,}{span(p['seconds']['value'] * 1e9):>10}{u['value']:>9.2f}{u['low']:>7.2f}-{u['high']:<6.2f}{p['efficiency']:>12.0%}   " + ", ".join(f"{NAMES[x['id']]} {pct(x['share'])}" for x in p["lost"][:3]))
    f = c["fit"]
    return "\n".join([*out, *([f"  Fitted: serial part {f['serial']:.3%}, crosstalk {f['crosstalk']:.4%} (modelled, {f['points']} sizes)"] if f else [])])


# --- the page ---

def page(job) -> dict:
    """What the page needs at once: columns instead of rows, so that 10,000 devices stay small. Grids come one by one."""
    d, rows = job["devices"], answer.transfers(job)
    split = [answer.device_split(x) for x in d]
    cols = {k: [x[k] for x in d] for k in ("rank", "node", "device", "length", "caused", "held", "steps", "items", "remote", "kind")}
    cols.update({k: [round(s[k], 5) for s in split] for k in SPLIT})
    cols["memory"] = [x["memory"]["peak"] if x["memory"] else None for x in d]
    hosts = list(dict.fromkeys(str(x["node"]) for x in d))
    where = {x["rank"]: str(x["node"]) for x in d}
    fine = len(d) <= 64
    at = {x: i for i, x in enumerate([x["rank"] for x in d] if fine else hosts)}
    cells = {}
    for r in rows:                      # a cell for each pair of ranks, or of machines when there are many: the slowest beside its usual, and all bytes
        if r["what"] != "pair":
            continue
        a, b = map(int, r["who"].split(">"))
        a, b = (a, b) if fine else (where.get(a), where.get(b))
        if a in at and b in at:
            c = cells.setdefault((at[a], at[b]), [at[a], at[b], 0, 0.0, None])
            c[2] += int(r["bytes"] * r["count"])
            c[3] += r["seconds"]
            c[4] = r["speed"] if c[4] is None else min(c[4], r["speed"])
    late = answer.lateness(job)
    s = small(job, 24)
    return {**s, "findings": answer.findings(job), "devices": cols, "columns": job["columns"], "links": {"of": "ranks" if fine else "machines", "names": [x["rank"] for x in d] if fine else hosts, "cells": list(cells.values())[:20000], "left_out": max(0, len(cells) - 20000)},
            "groups": sorted(({k: r[k] for k in ("who", "op", "bytes", "link", "count", "speed", "limit", "ranks")} for r in rows if r["what"] == "group"), key=lambda r: r["speed"])[:200], "when": job.get("when"), "wall": job["chain"]["wall"],
            "step_late": [[x["loop"], x["step"], x["rank"], round(x["over_mean"] / x["length"], 4) if x["length"] else 0] for x in late["steps"]][:4096], "kinds": job["kinds"], "level": job["level"], "clock": job["clock"], "names": NAMES}
