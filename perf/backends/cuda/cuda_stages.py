"""What a timeline inside one launch shows: the time in each stage, who waited, and which stage would shorten the launch.

A timeline says when, not why: working time stays `unexplained` in the record, because nothing in it says what limited the work.
"""
from __future__ import annotations

import hashlib
import statistics
from collections import defaultdict
from pathlib import Path

from cuda_traces import GAP, WAIT, WORK, Trace

MOST_SPANS = 20_000
TRIED = 12          # stages the replay tries, the largest first


def segments(trace: Trace) -> dict:
    """worker -> [(start, end, stage, state)] with no overlap: at each moment the span that started last counts. Time between spans is a GAP."""
    by = defaultdict(list)
    for w, name, a, b, state in trace.spans:
        by[w].append((a, b, name, state))
    out = {}
    for w, spans in by.items():
        done, stack, now = [], [], spans[0][0]

        def upto(t):
            nonlocal now
            while now < t:
                while stack and stack[-1][1] <= now:
                    stack.pop()
                end = min(t, stack[-1][1]) if stack else t
                name, state = stack[-1][2:] if stack else ("", GAP)
                if done and done[-1][1:] == (now, name, state) and state == GAP:
                    done[-1] = (done[-1][0], end, name, state)
                else:
                    done.append((now, end, name, state))
                now = end
        for s in spans:
            upto(s[0])
            stack.append(s)
        upto(max(s[1] for s in spans))
        out[w] = done
    return out


def per_sm(trace: Trace, segs: dict) -> dict:
    """SM -> {(state, stage): seconds}. A moment goes to the stages being worked on, shared equally by the workers in them; to waiting only
    when no worker works; to a gap when they are all between stages; and to `before`, `after` or `empty` when the SM has none."""
    edges = defaultdict(list)
    for w, ss in segs.items():
        for a, b, name, state in ss:
            edges[trace.workers[w]] += [(a, 1, state, name), (b, -1, state, name)]
    out = {}
    for sm, es in edges.items():
        es.sort(key=lambda e: e[0])
        got, live, now = defaultdict(float), {WORK: defaultdict(int), WAIT: defaultdict(int), GAP: defaultdict(int)}, es[0][0]
        got["before", ""] = now
        for t, d, state, name in es:
            if t > now:
                on = next((s for s in (WORK, WAIT, GAP) if live[s]), None)
                if on is None:
                    got["empty", ""] += t - now
                else:
                    n = sum(live[on].values())
                    for stage, k in live[on].items():
                        got[on, stage] += (t - now) * k / n
                now = t
            live[state][name] += d
            if not live[state][name]:
                del live[state][name]
        got["after", ""] = trace.length - now
        out[sm] = dict(got)
    return out


def replay(trace: Trace, segs: dict, stage: str | None, factor: float, wide: bool) -> float:
    """How long the launch would take if `stage` took `factor` of its time.

    The file doesn't say who released whom. A wait is taken to end when the last other worker to finish a piece of work before it did so
    (`wide` false), or when every piece of work that had finished by then has (`wide` true, as at a barrier for everyone). A wait during
    which nobody finished anything keeps its length. A worker that took over an SM starts when the one before it has left.
    """
    rows = []
    for w, ss in segs.items():
        rows += [(b, state == WAIT, w, i, a, name, state) for i, (a, b, name, state) in enumerate(ss)]
    rows.sort(key=lambda r: r[:4])
    begin, left = {}, defaultdict(list)
    for w, ss in segs.items():
        left[trace.workers[w]].append((ss[-1][1], w))
    for w, ss in segs.items():
        gone = [x for x in left[trace.workers[w]] if x[0] <= ss[0][0] and x[1] != w]
        begin[w] = max(gone) if gone else None
    new, most, last, before = {}, 0.0, (0.0, []), (0.0, [])
    for b, waits, w, i, a, name, state in rows:
        if i:
            start = new[w]
        elif begin[w]:
            start = new[begin[w][1]] + a - begin[w][0]
        else:
            start = a
        if waits:
            others = [n for x, n in last[1] if x != w]
            freed, by = (last[0], others) if others else (before[0], [n for x, n in before[1] if x != w])
            if by and freed > a:
                end = max(start, (most if wide else max(by)) + b - freed)
            else:
                end = start + b - a
        else:
            end = start + (b - a) * (factor if state == WORK and name == stage else 1)
        new[w] = end
        if state == WORK:
            most = max(most, end)
            if b != last[0]:
                before, last = last, (b, [])
            last[1].append((w, end))
    return max(new.values())


def stages(trace: Trace, segs: dict, sms: dict) -> list[dict]:
    """One row for each stage, the largest first. Shares are of the whole launch, averaged over the SMs in the file."""
    n, total = len(sms), trace.length
    seen = defaultdict(lambda: {"count": 0, "long": [], "start": total, "end": 0.0})
    worked = {name for _, name, _, _, state in trace.spans if state == WORK}
    for w, name, a, b, state in trace.spans:
        if state == WORK or state == WAIT and name not in worked:      # a wait inside a stage is not another run of it
            r = seen[name]
            r["count"] += 1
            r["long"].append(b - a)
            r["start"], r["end"] = min(r["start"], a), max(r["end"], b)
    out = []
    for name, r in seen.items():
        work = {sm: g.get((WORK, name), 0.0) for sm, g in sms.items()}
        mean, top = sum(work.values()) / n, max(work, key=work.get)
        out.append({"name": name, "share": mean / total, "waiting": sum(g.get((WAIT, name), 0.0) for g in sms.values()) / n / total,
                    "count": r["count"], "median_s": statistics.median(r["long"]), "start": r["start"], "end": r["end"],
                    "most_unit": top, "most_over_mean": work[top] / mean if mean else None, "saves": None, "source": "recorded"})
    out.sort(key=lambda s: -s["share"])
    if trace.aligned and trace.complete:
        for s in out[:TRIED]:
            saved = [max(0.0, 1 - replay(trace, segs, s["name"], 0.5, wide) / total) for wide in (False, True)]
            s["saves"] = {"low": min(saved), "high": max(saved)}
    return out


def explain(trace: Trace, path) -> tuple[dict, list[dict]]:
    """A record for the trace, and its stages."""
    segs = segments(trace)
    sms = per_sm(trace, segs)
    rows, n, total = stages(trace, segs, sms), len(sms), trace.length

    def share(*states):
        return sum(v for g in sms.values() for (state, _), v in g.items() if state in states) / n / total
    waits, late, early = share(WAIT), share("before"), share("after", "empty")
    work, gaps = share(WORK), share(GAP)
    whole = trace.aligned and trace.complete
    unit = "SM" if n == 1 else "SMs"
    causes = []
    if waits > 0:
        most = max(rows, key=lambda r: r["waiting"])
        causes.append({"id": "sync", "share": waits, "source": "recorded", "evidence": f"for this part of the run every {trace.kind} on the SM was in a "
                       f"wait, most of it in {most['name']} ({most['waiting']:.1%} of the run); averaged over {n} {unit}"})
    if whole and early > 0:
        causes.append({"id": "imbalance", "share": early, "source": "recorded", "detail": "SMs with nothing left to do",
                       "evidence": f"averaged over {n} {unit}, the time an SM stood empty after its first {trace.kind} began"})
    if whole and late > 0:
        causes.append({"id": "launch", "share": late, "source": "recorded", "evidence": f"averaged over {n} {unit}, the time before the SM's first {trace.kind} began"})
    causes.sort(key=lambda c: -c["share"])
    busy = {sm: sum(v for (state, _), v in g.items() if state == WORK) / total for sm, g in sms.items()}
    everyone = sum(busy.values()) or 1.0
    units = [{"id": sm, "kind": "SM", "parent": None, "busy": min(1.0, busy[sm]), "share": busy[sm] / everyone, "source": "recorded",
              "causes": [{"id": "sync", "share": min(1.0, w)}] if (w := sum(v for (s, _), v in sms[sm].items() if s == WAIT) / total) else []}
             for sm in sorted(sms, key=lambda s: [int(x) for x in s.split() if x.isdigit()])]
    lone = {w: sum(b - a for a, b, _, s in ss if s == WORK) for w, ss in segs.items()}
    allwork = sum(lone.values()) or 1.0
    units += [{"id": w, "kind": trace.kind, "parent": trace.workers[w], "busy": min(1.0, lone[w] / total), "share": lone[w] / allwork, "causes": [],
               "source": "recorded"} for w in segs]
    caveats = [f"This is a timeline {trace.tool} saved earlier. Nothing was run, and the file doesn't say which GPU it came from.",
               "It says when each stage ran, not why it took that long: time spent working is under unexplained.",
               "The stamps themselves take time, and the file doesn't say how much.", *trace.caveats]
    if whole:
        caveats.append("The file doesn't say who released each wait. What a faster stage would save is modelled from who finished just before, once "
                       "for that one alone and once for everyone.")
    spans = trace.spans
    if len(spans) > MOST_SPANS:
        keep = sorted(range(len(spans)), key=lambda i: spans[i][2] - spans[i][3])[:MOST_SPANS]
        caveats.append(f"Of {len(spans):,} spans only the {MOST_SPANS:,} longest are kept here. The shares use all of them.")
        spans = [spans[i] for i in sorted(keep)]
    path = Path(path)
    rec = {"format": 1, "backend": "cuda", "target": {"name": "an NVIDIA GPU the trace doesn't name", "detail": ", ".join(x for x in (f"{trace.tool} trace", trace.detail) if x)},
           "subject": {"file": path.name, "function": trace.name, "digest": hashlib.sha256(path.read_bytes()).hexdigest()},
           "workload": {"inputs": "whatever the traced run used", "generated": False},
           "metric": {"name": "time of one launch" if whole else "time the trace covers", "unit": "ms", "value": total * 1e3, "low": min(*trace.runs, total) * 1e3,
                      "high": max(*trace.runs, total) * 1e3, "samples": len(trace.runs), "source": "recorded"},
           "limit": None, "causes": causes, "unexplained": min(1.0, max(0.0, 1 - sum(c["share"] for c in causes))), "units": units, "moves": [],
           "spans": [{"unit": w, "name": name or "present, between stages", "start": a, "end": b, "cause": "sync" if state == WAIT else None,
                      "source": "recorded"} for w, name, a, b, state in spans],
           "lines": [], "advice": [], "caveats": caveats, "answer": ""}
    lead = rows[0] if rows and rows[0]["share"] > 0 else None
    said = f"The SMs spent {work:.0%} of the time working" + (f", most of it in {lead['name']} ({lead['share']:.0%})" if lead else "")
    said += (f", {waits:.0%} waiting" if any(x[4] == WAIT for x in trace.spans) else " (it marks no waits)") + (f" and {gaps:.0%} between stages" if gaps >= 0.005 else "")
    best = max((r for r in rows if r["saves"]), key=lambda r: (r["saves"]["low"] + r["saves"]["high"], r["share"]), default=None)
    if best and best["saves"]["high"] >= 0.01:
        lo, hi = best["saves"]["low"], best["saves"]["high"]
        said += f"; making {best['name']} twice as fast would shorten the launch the most, by {lo:.0%}" + (f" to {hi:.0%}" if round(hi - lo, 2) else "") + " (modelled)"
    if whole and n > 2:
        ends = {sm: total - g[("after", "")] for sm, g in sms.items()}
        slow = max(ends, key=ends.get)
        behind = (ends[slow] - statistics.median(ends.values())) / total
        if behind >= 0.05:
            over = max(rows, key=lambda r: sms[slow].get((WORK, r["name"]), 0) / total - r["share"])
            said += f"; {slow} finished {behind:.0%} of the launch after the middle SM, with the most extra time in {over['name']}"
            rec["advice"].append({"cause": "imbalance", "try": f"Give {slow} less of {over['name']}, or split that work into smaller pieces shared by every SM.",
                                  "predicted": {"low": max(0.0, 1 - behind), "high": 1.0},
                                  "why": f"The launch lasts until its last SM is done, and {slow} ran on alone for part of it."})
    rec["answer"] = said + "."
    return rec, rows


def table(rows: list[dict], cli) -> list[str]:
    """`own` is the stage's working time without the stages inside it; `if halved` is what the launch would lose if it took half as long."""
    out = [["own", "wait", "times", "middle", "if halved", "stage"]]
    for r in rows:
        s, uneven = r["saves"], r["most_over_mean"] or 0
        out.append([cli.part(r["share"]), cli.part(r["waiting"]), str(r["count"]), f"{r['median_s'] * 1e6:.3g} us",
                    f"-{s['low']:.0%} to -{s['high']:.0%}" if s else "not known",
                    cli.text(r["name"]) + (f" ({r['most_unit']} has {uneven:.1f}x the mean)" if uneven >= 1.2 and r["share"] >= 0.01 else "")])
    return cli.columns(out, right=(0, 1, 2, 3, 4))
