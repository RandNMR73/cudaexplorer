"""What the page, the terminal and an agent read from a recording: the run at a glance, pipeline rows, and signals, for a range of cycles."""
from __future__ import annotations

import fnmatch
import re

from . import build, design, explain, trace

MOST_ROWS, MOST_CYCLES = 2000, trace.WINDOW
NEAR = 2_500


def limits(note, start, end) -> tuple[int, int]:
    """A range of cycles inside the run, not longer than one window."""
    if any(isinstance(x, bool) or not isinstance(x, int) for x in (start, end)):
        raise ValueError("from and to must be whole cycles.")
    start, end = max(0, start), min(note["cycles"], end)
    if end <= start:
        raise ValueError(f"There is nothing between those cycles. The run has cycles 0 to {note['cycles'] - 1:,}.")
    if end - start > MOST_CYCLES:
        raise ValueError(f"Ask for at most {MOST_CYCLES:,} cycles at a time.")
    return start, end


def window_for(note, start, end) -> tuple[int, int]:
    """The windows are laid side by side, half overlapping, so that moving about in one place reads the recording once."""
    at = start // NEAR * NEAR
    return (at, at + 2 * NEAR) if end <= at + 2 * NEAR else (start, end)


def named(d, u, group, r) -> dict:
    """A rule in the design's words, with its signals for this unit."""
    rule = explain.rule_of(d.get("ISSUE"), group, r)
    if rule is None:
        return {"cause": None, "detail": "no rule of the description fits", "signals": []}
    return {"cause": rule["cause"], "detail": rule["detail"], "signals": [design.fill(s, u["at"]) for s in rule.get("signals", [])]}


def starting(d, u) -> list:
    """The signals that say which instruction a unit has and when it starts: what to show when nothing waits."""
    s = d.get("ISSUE")
    if "show" in s:
        return s["show"]
    words = [w for k in ("valid", "fires", "pc", "tag") for w in re.findall(r"[A-Za-z_]\w*(?:\[\w+\])*", design.fill(s.get(k, ""), u["at"]))]
    return [w for w in dict.fromkeys(words) if w in d.ids]


def overview(note) -> dict:
    """The run without its cycles: what a page needs before it asks for a range."""
    d = design.load(note["design"])
    a = explain.accounted(note)
    s = d.get("ISSUE")
    rules = {f"{i}:{g}:{r}": named(d, u, g, r) for i, u in enumerate(a.issuers) for g, k in ((1, "waits"), (2, "idle")) for r in [*range(len(s[k])), trace.UNKNOWN]}
    first, stages = set(), []
    for t in d.get("STAGES"):
        if t["name"] not in first:
            first.add(t["name"])
            stages.append({"name": t["name"], "end": bool(t.get("end"))})
    bits = note["bits"]
    return {"id": note["id"], "design": {"name": d.name, "title": d.get("TITLE"), "about": d.get("ABOUT"), "licence": d.get("SOURCE")["licence"],
                                         "url": (d.get("SOURCE").get("fetch") or {}).get("url"), "commit": (d.get("SOURCE").get("fetch") or {}).get("commit")},
            "target": note["target"], "row": d.get("ROW", "instruction"), "file": note["file"], "name": note["name"], "source": note["source"], "cycles": note["cycles"], "done": note["done"], "wrong": note["wrong"],
            "window": note["window"], "seconds": note["seconds"], "code": note["rows"], "units": [{"name": u["unit"], "kind": u["kind"], "alive": u["alive"], "signals": starting(d, u)} for u in a.issuers],
            "stages": stages, "rules": rules,
            "signals": [{"name": x["name"], "path": x["path"], "bits": bits.get(str(i)), "window": x["window"]} for i, x in enumerate(d.sites)]}


def strip(note, buckets=600) -> list:
    """Each unit's run in equal pieces: the group and rule that took the most of each. For finding a place in a long run."""
    a, n = explain.accounted(note), max(1, min(buckets, note["cycles"]))
    size, out = note["cycles"] / n, []
    for i, u in enumerate(a.issuers):
        took = [{} for _ in range(n)]
        for lo, hi, key in [*((x[0], x[1], f"{i}:{x[2]}:{x[3]}") for x in u["segments"]), *((c, c + 1, "work") for c, *_ in u["issues"])]:
            k = int(lo / size)
            while lo < hi and k < n:
                to = min(hi, (k + 1) * size)
                took[k][key] = took[k].get(key, 0) + to - lo
                lo, k = to, k + 1
        if u["alive"]:
            out.append({"unit": u["unit"], "pieces": [max(t, key=t.get) if t else None for t in took]})
    return out


def rows(note, start, end, unit=None, most=MOST_ROWS) -> dict:
    """The instructions in the pipeline between two cycles, with the cycles of each stage and each wait, and the waits of a unit that had no instruction."""
    start, end = limits(note, start, end)
    d = design.load(note["design"])
    a = explain.accounted(note, window_for(note, start, end))
    names = [u["unit"] for u in a.issuers]
    if unit is not None and unit not in names:
        raise LookupError(f"There is no unit {unit}. There are: {', '.join(names)}.")
    code = {r["pc"]: r for r in note["rows"]}
    out, more = [], 0
    for r in a.rows:
        if unit is not None and names[r["issuer"]] != unit:
            continue
        marks = sorted(((n, i, name, last) for i, (name, (n, last)) in enumerate(r["marks"].items())), key=lambda m: (m[0], m[1]))
        stages = [[n, marks[i + 1][0] if i + 1 < len(marks) else n + 1, name] for i, (n, _, name, _) in enumerate(marks)]
        if stages[-1][1] <= start or stages[0][0] >= end:
            continue
        if len(out) >= most:
            more += 1
            continue
        line = code.get(r["pc"], {})
        out.append({"tag": r["tag"], "pc": r["pc"], "unit": names[r["issuer"]], "line": line.get("line"), "text": line.get("text", ""), "ended": marks[-1][3],
                    "stages": [s for s in stages if s[1] > s[0]], "waits": [[lo, hi, f"{r['issuer']}:{g}:{x}", by or None] for lo, hi, g, x, by in r["waits"]]})
    empty = []
    for i, u in enumerate(a.issuers):
        if unit in (None, u["unit"]):
            empty += [{"unit": u["unit"], "start": max(start, x[0]), "end": min(end, x[1]), "rule": f"{i}:{x[2]}:{x[3]}"}
                      for x in trace.between(u["segments"], start, end) if x[5] < 0]
    return {"from": start, "to": end, "rows": out, "empty": empty, "more": more}


def chosen(note, asked) -> list:
    """Names as given, or every one that a pattern fits: valid[w], miss*."""
    every, out = list(design.load(note["design"]).ids), []
    for a in asked:
        pattern = re.sub(r"\[[a-z]\w*\]", "[*]", a)
        out += [a] if a in every else fnmatch.filter(every, pattern.replace("[", "\0").replace("]", "[]]").replace("\0", "[[]")) or [a]
    return list(dict.fromkeys(out))


def signals(note, names, start, end) -> dict:
    """The changes of some signals between two cycles. One recorded only in the window is empty outside it, and says so."""
    start, end = limits(note, start, end)
    d = design.load(note["design"])
    unknown = [n for n in names if n not in d.ids]
    if unknown:
        raise LookupError(f"There is no signal {', '.join(unknown[:5])}. There are: {', '.join(list(d.ids)[:60])}{'…' if len(d.ids) > 60 else ''}")
    lo, hi = note["window"]
    got, out = trace.signals(d, explain.record_file(note), names, start, end, explain.accounted(note), (lo, hi)), {}
    for n in names:
        site = d.sites[d.ids[n]]
        missing = site["window"] and (start < lo or end > hi)
        out[n] = {"path": site["path"], "bits": note["bits"].get(str(d.ids[n])), "changes": [c for c in got[n] if not site["window"] or lo <= c[0] < hi]}
        if missing:
            out[n]["missing"] = f"only recorded in cycles {lo:,} to {hi - 1:,}"
    return {"from": start, "to": end, "signals": out}


def longest(note, line=None, pc=None, cause=None) -> dict | None:
    """The longest wait of a source line, of an instruction or for a cause: where to look first. A line that never waited gives its first start."""
    a = explain.accounted(note)
    pcs = {r["pc"] for r in note["rows"] if (line is None or r["line"] == line) and (pc is None or r["pc"] == pc)}
    s = a.design.get("ISSUE")
    best = None
    for i, u in enumerate(a.issuers):
        for x in u["segments"]:
            rule = explain.rule_of(s, x[2], x[3])
            if cause and (not rule or rule["cause"] != cause):
                continue
            fits = x[4] in pcs and x[5] >= 0 if line is not None or pc is not None else True
            if (x[2] == 1 or cause) and fits and (best is None or x[1] - x[0] > best["end"] - best["start"]):
                best = {"unit": u["unit"], "start": x[0], "end": x[1], "tag": x[5], "rule": f"{i}:{x[2]}:{x[3]}"}
    if best is None:
        first = min(((c, i) for i, u in enumerate(a.issuers) for c, r, at, _ in u["issues"]
                     if (at in pcs if line is not None or pc is not None else True) and (not cause or (r >= 0 and s["work"][r]["cause"] == cause))), default=None)
        if first:
            best = {"unit": a.issuers[first[1]]["unit"], "start": first[0], "end": first[0] + 1, "tag": None, "rule": None}
    return best


# --- as text ---

LETTERS = "FDSQXMCWABEGHIJKLNOPRTUVYZ"


def letters(stages) -> dict:
    """A letter for each stage: its own first letter when it is free. Lower-case is left for the reasons to wait."""
    out = {}
    for s in stages:
        out[s["name"]] = next(c for c in [*s["name"].upper(), *LETTERS] if c.isalpha() and c not in out.values())
    return out


def rows_text(note, start, end, unit=None, wide=160) -> str:
    """Pipeline rows as a chart of letters, one character a cycle; a longer range says so instead of wrapping."""
    d = design.load(note["design"])
    got, seen = rows(note, start, end, unit), overview(note)
    start, end = got["from"], min(got["to"], got["from"] + wide)
    key, used = letters(seen["stages"]), {}
    out = []
    for r in got["rows"]:
        if r["stages"][0][0] >= end:
            continue
        line = [" "] * (end - start)

        def put(lo, hi, c, line=line):
            for n in range(max(lo, start), min(hi, end)):
                line[n - start] = c
        for lo, hi, name in r["stages"]:
            put(lo, hi, key[name])
        for lo, hi, rule, _ in r["waits"]:
            put(lo, hi, used.setdefault(seen["rules"][rule]["detail"], "abcdefghijklmnopqrstuvwxyz"[len(used) % 26]))
        out.append(f"{r['unit'][:9]:<9} {r['line'] or '':>4} {r['text'][:26]:<26} |{''.join(line)}|")
    head = [f"{d.get('TITLE')}, simulated. Cycles {start:,} to {end - 1:,} of {note['cycles']:,}, one character each."]
    foot = ["Stages: " + ", ".join(f"{c} {n}" for n, c in key.items())]
    if used:
        cause = {v["detail"]: v["cause"] for v in seen["rules"].values()}
        foot.append("Waits:  " + ", ".join(f"{c} {detail} ({cause[detail]})" for detail, c in used.items()))
    if got["more"] or end < got["to"]:
        foot.append(f"Cut to {end - start} cycles and {len(got['rows'])} rows: ask for a shorter range, or use --json.")
    return "\n".join(head + [f"{'unit':<9} line {d.get('ROW', 'instruction'):<26} |"] + out + foot)


def signals_text(note, names, start, end) -> str:
    got = signals(note, names, start, end)
    out = [f"Simulated. Cycles {got['from']:,} to {got['to'] - 1:,}. Each value holds until the next."]
    for n, s in got["signals"].items():
        def show(x, s=s):
            return x if isinstance(x, str) else str(x) if (s["bits"] or 0) <= 8 else hex(x)
        out.append(f"{n:<16} " + ("  ".join(f"{c:,}:{show(x)}" for c, x in s["changes"][:200]) or "no change recorded") + ("  …" if len(s["changes"]) > 200 else "")
                   + (f"  ({s['missing']})" if s.get("missing") else ""))
    return "\n".join(out)


def vcd(note, names, start, end) -> str:
    """The same signals as a VCD file, which GTKWave, Surfer and other viewers open. One cycle is one time step."""
    got = signals(note, names, start, end)["signals"]
    codes = {n: "".join(chr(33 + i // 94 ** k % 94) for k in range(2)) for i, n in enumerate(got)}
    out = ["$comment one time step is one clock cycle, simulated $end", "$timescale 1ns $end", "$scope module design $end"]
    out += [f"$var wire {s['bits'] or 1} {codes[n]} {re.sub(r'[^A-Za-z0-9_]', '_', n).strip('_')} $end" for n, s in got.items()]
    out += ["$upscope $end", "$enddefinitions $end"]
    last = None
    for c, n, x in sorted((c, n, int(x, 16) if isinstance(x, str) else x) for n, s in got.items() for c, x in s["changes"]):
        if c != last:
            out.append(f"#{c}")
            last = c
        out.append(f"{x}{codes[n]}" if got[n]["bits"] == 1 else f"b{x:b} {codes[n]}")
    return "\n".join([*out, f"#{end}", ""])


def described(name=None) -> list[dict]:
    """Every design here, whether its description is right, and whether its source and simulator are ready."""
    out = []
    for n in [name] if name else design.names():
        try:
            d = design.load(n)
        except design.Wrong as err:
            out.append({"name": n, "ok": False, "why": str(err)})
            continue
        got = build.fetched(d)
        out.append({"name": n, "ok": True, "title": d.get("TITLE"), "about": d.get("ABOUT"), "suffixes": list(d.get("SUFFIXES", ())), "fetched": got, "params": d.get("PARAMS", {}),
                    "targets": [{"id": t, "name": v["name"], "built": bool(got and build.built(d, t))} for t, v in d.get("TARGETS").items()]})
    return out
