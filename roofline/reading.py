"""What a point on the roofline says, in numbers first and then in words: which ceiling holds it, what reaching it would give, and what usually gets there.

A ceiling gives a least time: so many operations, or so many bytes, at the most the hardware does. The measured time is at least the longest of them. So
`share` = least time / measured time says how close a ceiling is, and 1 / share the most that everything else could still give while the work stays the same.
A share is only as good as the count behind it: counted operations are certain, bytes from a cache model are not, and each limit says which it is.
"""
from __future__ import annotations

import ceilings as roof

NEAR, OVER = 0.75, 1.05             # at a ceiling; past one, which can't be, so the count or the ceiling is off
WORTH = 1.1                         # a step that gives less isn't offered
FLOATS = ("f64", "f32", "f16", "bf16")


def _clocked(c, ghz):
    """A ceiling's value for a run at this clock: what follows the core's clock is kept per cycle."""
    return c["cycle"] * ghz * 1e9 if c.get("cycle") and ghz else c["value"]


def _parts(key):
    return key.split(".")


def _rate(chip, cores, key, ghz):
    """(instructions a second of this kind, the ceiling it rests on, whether it was borrowed from another type)"""
    type_, form, how = _parts(key)
    got = [c for c in roof.pick(chip, cores, type=type_, form=form, how=how) if c.get("each")]
    if got:
        return _clocked(got[0], ghz) / got[0]["each"], got[0], False
    for other in ("f32", "f64"):                            # the same units take it: as many instructions a cycle as a 32-bit addition
        got = [c for c in roof.pick(chip, cores, type=other, form=form, how="add") if c.get("each")]
        if got:
            return _clocked(got[0], ghz) / got[0]["each"], got[0], True
    return None, None, True


def arithmetic(point, chip, cores, ghz):
    """The least time its own arithmetic instructions take, all units busy: (seconds, notes, ceilings used)."""
    seconds, used, borrowed = 0.0, [], []
    turns = point.get("turns") or {}
    if turns:
        for key, n in turns.items():
            rate, c, other = _rate(chip, cores, key, ghz)
            if not rate:
                return None, [f"The chip's rate for {key} isn't known."], []
            seconds += n / rate
            used.append(c["id"])
            if other:
                borrowed.append(key)
        return seconds, [f"{', '.join(borrowed)}: taken to start as often as a 32-bit addition."] if borrowed else [], sorted(set(used))
    for key, n in (point.get("slots") or point.get("ops") or {}).items():
        type_, form, how = _parts(key)
        got = roof.pick(chip, cores, type=type_, form=form, how=how)
        if not got and type_ == "f32":                      # a square root, a sine: no rate is known, and it is no faster than an addition
            got = roof.pick(chip, cores, type=type_, form=form, how="add")
            borrowed.append(how)
        if not got:
            return None, [f"The chip's rate for {key} isn't known."], []
        seconds += n / _clocked(got[0], ghz)
        used.append(got[0]["id"])
    return seconds, [f"{', '.join(borrowed)}: taken to be as fast as an addition, and it is slower."] if borrowed else [], used


def limits(point, chip, cores, ghz=None) -> list:
    """[{"id", "what", "seconds", "share", "certain", "from", ...}], the closest first. `own` limits that came with the point are among them."""
    T, out = point["seconds"], []
    ghz = ghz or next((s.get("ghz") for s in chip["scopes"] if s["id"] == cores), None)
    if sum((point.get("ops") or {}).values()) and not any(x["id"] == "arithmetic" for x in point.get("own") or []):
        sec, notes, used = arithmetic(point, chip, cores, ghz)
        if sec:
            kinds = sorted(point["ops"].items(), key=lambda kv: -kv[1])
            type_, form, how = _parts(kinds[0][0])
            what = f"arithmetic: {roof.said({'type': type_, 'form': form, 'how': how})}" + (", and others" if len(kinds) > 1 and kinds[1][1] > 0.1 * kinds[0][1] else "")
            ceil = [c for c in chip["ceilings"] if c["id"] in used]
            loose = max([c["value"] / c["range"][0] for c in ceil if c.get("range")], default=1)
            if loose > 1:
                notes = [*notes, f"The runs that measured this ceiling differ by {loose - 1:.0%}, and the best one is used."]
            out.append({"id": "arithmetic", "what": what, "seconds": sec, "certain": point.get("ops_source") in ("counted", "measured") and not point.get("at_least") and all(c["source"] == "measured" for c in ceil), "notes": notes,
                        **({"range": [sec, sec * loose], "loose": loose} if loose > 1 else {}), "count": point.get("ops_source"), "ceiling": used, "ceiling_source": sorted({c["source"] for c in ceil})})
    for level, b in (point.get("bytes") or {}).items():
        if b.get("read") is None or not b["read"] + (b["written"] or 0):
            continue
        c = roof.bandwidth(chip, cores, level, b["read"], b["written"] or 0)
        if not c:
            continue
        rate, total = _clocked(c, ghz), b["read"] + b["written"]
        one = {"id": level, "what": f"the bandwidth of {roof.level_said(chip, level)}", "seconds": total / rate, "bytes": total, "certain": b["source"] in ("counted", "measured") and c["source"] == "measured",
               "notes": [], "count": b["source"], "ceiling": c.get("between") or [c["id"]], "ceiling_source": [c["source"]], "rate": rate}
        loose = c["value"] / c["range"][0] if c.get("range") else 1         # how much lower the roof was in its worst run
        if b.get("range") or loose > 1:
            low, high = b.get("range") or [total, total]
            one["range"] = [low / rate, high / rate * loose]
        if loose > 1:
            one["loose"] = loose
            one["notes"].append(f"The runs that measured this ceiling differ by {loose - 1:.0%}, and the best one is used.")
        out.append(one)
    out += [dict(x, notes=x.get("notes", [])) for x in point.get("own") or []]
    for x in out:
        x["share"] = x["seconds"] / T if T else None
        if "range" in x and T:
            x["share_range"] = [s / T for s in x["range"]]
    return sorted(out, key=lambda x: -x["seconds"])


def _least(ls, skip=()):
    return max((x["seconds"] for x in ls if x["id"] not in skip), default=0.0)


def _left(T, least):
    """The most that is left when this is the least time; None when so little is left that the roofline can't say."""
    return T / least if least > T / 1000 else None


def steps(point, chip, cores, ls, ghz=None) -> list:
    """What usually moves such a point, each with the most it could give: the measured time over the least time that would be left. [{"id", "do", "most", "if"}]"""
    T, ops = point["seconds"], point.get("ops") or {}
    ghz = ghz or next((s.get("ghz") for s in chip["scopes"] if s["id"] == cores), None)
    total, out = sum(ops.values()), []
    if not T:
        return []
    by = {x["id"]: x for x in ls}
    levels = [x["id"] for x in chip["levels"]]
    near = lambda k: k in by and by[k]["seconds"] >= 0.5 * ls[0]["seconds"]       # noqa: E731  lifting a ceiling that isn't near the closest one gives nothing
    if total and "arithmetic" in by and point.get("turns"):
        def with_(change):
            """The least time when each kind of operation is done as `change` says: {kind: (new kind, operations an instruction)}."""
            sec = 0.0
            for key, n in ops.items():
                new = change(key)
                got = roof.pick(chip, cores, type=_parts(new)[0], form=_parts(new)[1], how=_parts(new)[2])
                if not got:
                    return None
                sec += n / _clocked(got[0], ghz)
            return sec
        scalar = sum(n for k, n in ops.items() if ".scalar." in k)
        if scalar > 0.1 * total:
            sec = with_(lambda k: k.replace(".scalar.", ".vector."))
            if sec:
                own = [x["seconds"] for x in ls if x["id"] not in ("arithmetic",)]
                out.append({"id": "vectorise", "do": f"Vectorise: {scalar / total:.0%} of the operations are done one at a time.", "most": _left(T, max([sec, *own])),
                            "if": "the loop's turns don't depend on each other. A sum of floats does unless the compiler may reorder it (-ffast-math, or a pragma), which changes the last digits.", "lifts": "arithmetic"})
        adds = sum(n for k, n in ops.items() if k.endswith(".add") and _parts(k)[0] in FLOATS)
        if adds > 0.25 * total and near("arithmetic"):
            sec = with_(lambda k: k.replace(".add", ".fma") if _parts(k)[0] in FLOATS else k)
            if sec:
                out.append({"id": "fuse", "do": f"Fuse a multiplication with the addition after it: {adds / total:.0%} of the operations aren't fused.", "most": _left(T, max([sec, *(x["seconds"] for x in ls if x["id"] != "arithmetic")])),
                            "if": "additions and multiplications come in pairs. This counts as if all did (-ffp-contract=fast, or fma() in the source).", "lifts": "arithmetic"})
        small = {"f64": "f32", "f32": "f16"}
        wide = [t for t in small if sum(n for k, n in ops.items() if k.startswith(t + ".")) > 0.5 * total]
        if wide:
            t = wide[0]
            sec = with_(lambda k: k.replace(t + ".", small[t] + ".", 1) if k.startswith(t + ".") else k)
            if sec:
                out.append({"id": "smaller", "do": f"A smaller type: {roof.NAMES[small[t]]} in place of {roof.NAMES[t]} does twice the work an instruction and moves half the bytes.", "most": _left(T, max([sec, *(x["seconds"] / 2 for x in ls if x["id"] != "arithmetic")])),
                            "if": "the numbers can lose half their digits, and the data is kept in that type too.", "lifts": "all"})
            unit = roof.pick(chip, cores, type=t, form="unit")
            if unit:
                sec = total / unit[0]["value"]
                if sec < by["arithmetic"]["seconds"]:
                    out.append({"id": "unit", "do": "The matrix unit, through Apple's Accelerate library.", "most": _left(T, max([sec, *(x["seconds"] for x in ls if x["id"] not in ("arithmetic", "l1"))])),
                                "if": "the loop is a matrix multiply. It is the only thing that unit was measured with here.", "lifts": "arithmetic"})
    did, other = sum((point.get("turns") or {}).values()), point.get("beside") or 0
    if did and other > 0.25 * did and near("arithmetic") and by["arithmetic"]["seconds"] < NEAR * T:
        out.append({"id": "shuffles", "do": f"Fewer shuffles, conversions and constants set in the loop: {other:,.0f} beside {did:,.0f} instructions of arithmetic.", "most": _left(T, _least(ls)),
                    "if": "they take turns on the same units as the arithmetic. Most do on this core.", "lifts": "arithmetic"})
    for i, level in enumerate(levels):
        x = by.get(level)
        if not x or level in ("l1", "shared") or x["seconds"] < 0.2 * T or not near(level):
            continue
        deeper = [y for y in levels[i:] if y in by]
        names = roof.level_said(chip, levels[i - 1]) if i else "a nearer level"
        out.append({"id": f"block.{level}", "do": f"Work on pieces that fit in {names}, so that fewer bytes come through {roof.level_said(chip, level)}.", "most": _left(T, _least(ls, deeper)),
                    "if": f"the data is used more than once. A single pass over data that starts in {roof.level_said(chip, level)} can't avoid it: there, only fewer or smaller numbers help.", "lifts": level})
    per = next((s for s in chip["scopes"] if s["id"] == cores), {}).get("cores")
    if per == 1 and chip["kind"] == "cpu" and not point.get("threads"):
        every = max((s for s in chip["scopes"] if s["id"].startswith("all") or s["id"].startswith("P")), key=lambda s: s["cores"] or 0)
        sec, _, _ = arithmetic(point, chip, every["id"], None) if total else (0.0, [], [])
        rest, unknown = [sec] if sec else [], [] if sec or not total else ["arithmetic"]
        for level, b in (point.get("bytes") or {}).items():
            if level in by and level != "arithmetic":
                c = roof.bandwidth(chip, every["id"], level, b["read"], b["written"])
                if c:
                    rest.append(by[level]["bytes"] / c["value"])
                else:
                    unknown.append(roof.level_said(chip, level))
        # how many times one core's own bound falls when they all work, and no more than there are of them: what this core loses to waiting, the others lose too
        alone = max((x["seconds"] for x in ls), default=0.0)
        if rest and max(rest) > 0 and min(every["cores"], alone / max(rest)) > WORTH:
            out.append({"id": "cores", "do": f"More cores: {every['name']}.", "most": min(every["cores"], alone / max(rest)), "if": "the work can be split." + (f" What they get together from {' and '.join(unknown)} isn't known, so it may be less." if unknown else ""), "lifts": "all"})
    if point.get("slots") and "arithmetic" in by:
        idle = sum(point["slots"].values()) / max(1, total)
        out.append({"id": "lanes", "do": f"Keep a warp's lanes together: the ones that were off took {1 - 1 / idle:.0%} of its arithmetic.", "most": _left(T, max(by["arithmetic"]["seconds"] / idle, _least(ls, ("arithmetic",)))), "if": "the threads can be sorted or grouped by the way they branch.", "lifts": "arithmetic"})
    out = [x for x in out if x["most"] is None or x["most"] >= WORTH]
    return out


def _times(x):
    if x < 1.2:
        return f"{x:.2f}x"
    return f"{x:.1f}x" if x < 10 else f"{x:.0f}x"


def _pct(x):
    return f"{x:.0%}" if x >= 0.095 or not x else f"{x:.1%}"


def _reached(x):
    return "over 100%" if x > OVER else _pct(min(1.0, x))


def read(point, chip, cores, ghz=None) -> dict:
    """{"state", "says", "limits", "steps", "certain": [...], "uncertain": [...], "next"}: everything the page, the command and the agent tool say about a point."""
    T = point.get("seconds")
    total, ls = sum((point.get("ops") or {}).values()), limits(point, chip, cores, ghz) if T else []
    sure, unsure = [], []
    if point.get("ops_source") in ("counted", "measured"):
        sure.append(f"The operations: {point['ops_source']}, {total:,.0f}.")
    elif total:
        unsure.append(f"The operations are {point.get('ops_source') or 'not known'}.")
    if point.get("at_least"):
        unsure.append("The recording was cut, so the operations and bytes are the least there were: the real point lies higher, and every share is at least what it says.")
    for level, b in (point.get("bytes") or {}).items():
        name = roof.level_said(chip, level)
        if b["source"] in ("counted", "measured"):
            sure.append(f"The bytes at {name}: {b['source']}.")
        elif b["source"] == "unknown" or b.get("read") is None:
            unsure.append(f"What went through {name} isn't known.")
        elif not b["read"] + (b["written"] or 0) and not (b.get("range") or [0, 0])[1]:
            unsure.append(f"Nothing goes through {name}, by the model.")
        else:
            more = f" {b.get('why', 'By which line is dropped')}, it could be {b['range'][0]:,.0f} to {b['range'][1]:,.0f}." if b.get("range") and b["range"][1] > 1.1 * b["range"][0] else ""
            unsure.append(f"The bytes at {name} are {b['source']}, not counted by the hardware.{more}")
    if not T:
        x = intensity(point)
        allowed = [(c, x[c["level"]] * c["value"]) for c in chip["ceilings"] if c["kind"] == "bytes" and c["cores"] == cores and x.get(c["level"])]
        says = "This run has no time, so nobody can say how far it is from a ceiling. "
        top = roof.pick(chip, cores)
        if allowed and top and total:
            c, most = min(allowed, key=lambda a: a[1])
            sec, _, _ = arithmetic(point, chip, cores, ghz)
            best = total / sec if sec else top[0]["value"]
            says += (f"With this many operations a byte, {roof.level_said(chip, c['level'])} allows {_rate_said(most)}, less than the {_rate_said(best)} its arithmetic could reach: memory would limit it." if most < best
                     else f"With this many operations a byte, {roof.level_said(chip, c['level'])} would allow {_rate_said(most)}, more than the {_rate_said(best)} its arithmetic could reach: arithmetic would limit it.")
        return {"state": "untimed", "says": says.strip(), "limits": [], "steps": [], "certain": sure, "uncertain": unsure, "next": None, "most": None}
    if not ls:
        why = ("The chip's ceilings for this work aren't known" if total else "Neither its operations nor its bytes are known" if point.get("ops_source") == "unknown" else "It does no arithmetic on data and moves no bytes that could be counted")
        return {"state": "unknown", "says": f"{why}, so the roofline says nothing about it.", "limits": [], "steps": [], "certain": sure, "uncertain": unsure, "next": None, "most": None}
    top, st = ls[0], steps(point, chip, cores, ls, ghz)
    over = [x for x in ls if (x.get("share_range") or [x["share"]])[0] > OVER]
    for x in over:
        unsure.append(f"It passes {x['what']} ({_pct(x['share'])}), which can't be: " + ("that ceiling is worked out from reads alone and writes alone, and a mix can do better; or the modelled bytes are too many." if x["ceiling_source"] == ["modelled"] and x["count"] == "modelled" else "the modelled bytes are too many, or that bandwidth is higher than what is known of it." if x["count"] == "modelled" else "the ceiling is too low, or the clock was higher than while it was measured."))
    share = min(top["share"], 1.0)
    if top["share"] > OVER and top not in over:
        unsure.append(f"By the usual way a cache drops lines it would pass {top['what']} ({_pct(top['share'])}), which can't be. With another way it stays under it, so the bytes are somewhere between.")
    if over:                                                # what can't be so says nothing; the next one down does
        rest = [x for x in ls if x not in over]
        firm = rest[0] if rest else None
    else:
        firm = top
    if not firm:
        state, says = "past", f"By these counts it is past {top['what']}, so the roofline can't say how much is left."
    elif over:
        state, says = "past", f"By these counts it asks more than {over[0]['what']} gives, so that is where it most likely waits, but the count or the ceiling is off, so the share isn't known. After it comes {firm['what']}, at {_pct(firm['share'])}."
    elif not total and point.get("ops_source") == "unknown" and share < NEAR:
        state = "between" if share >= 0.4 else "waits"
        says = f"How many operations it does isn't known, so arithmetic may be its limit. Of the limits that are known, the closest is {top['what']}, which explains {_pct(share)} of the time."
    elif not total and not (share >= NEAR):
        state = "waits"
        says = (f"The roofline says little about this one. It does no arithmetic on data, and the closest ceiling, {top['what']}, explains only {_pct(share)} of its time. "
                "The rest is waiting: most often each load needs the one before it, and then latency counts, not bandwidth.")
    elif point.get("at_least") and share < NEAR:
        state = "cut"
        says = f"At least {_pct(share)} of the time is explained by {top['what']}, the closest ceiling. The recording was cut before the kernel's end, so it may be closer: what isn't recorded isn't counted."
    elif share >= NEAR:
        state = "memory" if top["id"] in [x["id"] for x in chip["levels"]] else "arithmetic" if top["id"] == "arithmetic" else "limited"
        says = f"Limited by {top['what']}: it reaches {_pct(share)} of it. With the same work, at most {_times(1 / share)} is left." if share < 0.995 else f"Limited by {top['what']}, and at it. With the same work nothing is left."
    elif share >= 0.4:
        state = "between"
        says = f"The closest ceiling is {top['what']}, reached to {_pct(share)}. So {_pct(1 - share)} of the time goes to something the roofline doesn't show, such as waiting for earlier results. At most {_times(1 / share)} without changing the work."
    else:
        state = "waits"
        says = f"No ceiling is near: the closest, {top['what']}, explains {_pct(share)} of the time. Most of it is waiting (for earlier results, for memory's latency, or for branches guessed wrong), and that comes before any ceiling." + (f" At most {_times(1 / share)} without changing the work." if share >= 0.01 else "")
    if top.get("share_range") and top["share_range"][1] > 1.1 * top["share_range"][0] and not over:
        says += f" Between {_pct(top['share_range'][0])} and {_pct(min(1, top['share_range'][1]))}, by {' and '.join((['which lines the cache keeps'] if (point['bytes'].get(top['id']) or {}).get('range') else []) + (['which run measured the ceiling'] if top.get('loose') else [])) or 'what is not known'}."
    second = next((x for x in ls if x is not top and x["share"] >= 0.7 * top["share"] and x["share"] > 0.4), None)
    if second and not over:
        says += f" {second['what'][:1].upper()}{second['what'][1:]} is close behind, at {_pct(second['share'])}: lifting only one of them gives at most {_times(top['share'] / second['share'])}."
    if firm and not firm["certain"]:
        unsure.append(f"That {firm['what']} is what limits it rests on {'a modelled count' if firm['count'] == 'modelled' else 'a ceiling that is ' + ' and '.join(firm['ceiling_source'])}.")
    key = {"memory": top["id"], "arithmetic": "arithmetic"}.get(state)
    st.sort(key=lambda s: (-(s["lifts"] in (key, "all")) if key else 0, s["id"] == "cores", -(s["most"] or 0)))
    nxt = None
    if state in ("waits", "between"):
        nxt = {"id": "wait", "do": "Find what it waits for first: " + ("`explorer.py cycles` shows which instruction waits for which." if chip["kind"] == "cpu" else "`why` says what the time went to."), "most": 1 / share if share >= 0.01 else None, "if": "", "lifts": ""}
        st.insert(0, nxt)
    elif state == "cut":
        nxt = {"id": "record", "do": "Record it again with less work a warp (fewer rounds of its loop), so that all of it is counted.", "most": None, "if": "", "lifts": ""}
        st.insert(0, nxt)
    elif st:
        nxt = st[0]
    return {"state": state, "says": says, "limits": ls, "steps": st, "certain": sure, "uncertain": unsure, "next": nxt, "most": 1 / share if share >= 0.01 and not over and state != "cut" else None}


def _rate_said(v, unit="operations a second"):
    for size, name in ((1e15, "P"), (1e12, "T"), (1e9, "G"), (1e6, "M")):
        if v >= size:
            return f"{v / size:.3g} {name} {unit}"
    return f"{v:.3g} {unit}"


def intensity(point) -> dict:
    """Operations a byte at each level."""
    total = sum((point.get("ops") or {}).values())
    return {k: total / (b["read"] + b["written"]) for k, b in (point.get("bytes") or {}).items() if b.get("read") is not None and b["read"] + (b["written"] or 0) and total}


def compare(before, after) -> dict:
    """Two attempts at one point, each with its reading: what changed, in words and numbers."""
    a, b = before["point"], after["point"]
    out = {"faster": a["seconds"] / b["seconds"] if a.get("seconds") and b.get("seconds") else None, "changes": []}
    turned = a["cycles"] / b["cycles"] if a.get("cycles") and b.get("cycles") else None
    if turned and out["faster"] and not 0.95 < out["faster"] / turned < 1.05:              # the clock was not the same, and that is no work of the code's
        out["changes"].append(f"The core's clock differed: {a['cycles'] / a['seconds'] / 1e9:.2f} GHz before, {b['cycles'] / b['seconds'] / 1e9:.2f} GHz now, so the seconds say {out['faster']:.2f}x. Counted in cycles, which the code decides, it is {turned:.2f}x.")
        out["seconds_say"], out["faster"] = out["faster"], turned
    ops = [sum((p.get("ops") or {}).values()) for p in (a, b)]
    if ops[0] and ops[1] and abs(ops[1] / ops[0] - 1) > 0.02:
        out["changes"].append(f"It does {_times(ops[1] / ops[0]) if ops[1] > ops[0] else _pct(ops[1] / ops[0]) + ' of'} the operations it did.")
    for level in a.get("bytes") or {}:
        x, y = a["bytes"][level], (b.get("bytes") or {}).get(level) or {}
        if x.get("read") is None or y.get("read") is None:
            continue
        p, q = x["read"] + x["written"], y["read"] + y["written"]
        if p != q and (not p or not q or max(p, q) / min(p, q) > 1.05):
            out["changes"].append(f"Bytes through {level.upper() if level != 'mem' else 'memory'}: {p:,.0f} before, {q:,.0f} now.")
    ra, rb = before["reading"], after["reading"]
    if ra["limits"] and rb["limits"]:
        x, y = ra["limits"][0], rb["limits"][0]
        out["changes"].append(f"It was at {_reached(x['share'])} of {x['what']}; now it is at {_reached(y['share'])} of {y['what']}." if x["what"] != y["what"] else f"{x['what'][:1].upper()}{x['what'][1:]}: {_reached(x['share'])} before, {_reached(y['share'])} now.")
    f = out["faster"]
    out["says"] = ("One of the two has no time." if not f else f"{_times(f)} faster." if f > 1.03 else f"{_times(1 / f)} slower." if f < 0.97 else f"The same {'number of cycles' if 'seconds_say' in out else 'time'}, within 3%.")
    return out
