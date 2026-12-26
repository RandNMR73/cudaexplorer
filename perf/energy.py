"""The `energy` of a performance record (perf/FORMAT.md, "Energy and power"): how a backend builds it, and what is checked. Standard library only.

    import energy
    rec["energy"] = energy.of(joules, seconds, kind="measured", source="measured", covers="the whole board, from its own counter")
    rec["energy"] = energy.unknown("an external meter's log beside the program's")       # no source here: say what would be needed
"""
from __future__ import annotations

import math
import re

KINDS = ("measured", "estimate", "modelled", "unknown")
SAY = {"measured": "measured", "estimate": "the maker's own estimate", "modelled": "modelled", "unknown": "not known"}
FROM = {"measured": "measured", "sampled": "measured", "translated": "measured", "recorded": "measured"}       # for a record from before `kind`
LISTS = {"causes": ("id",), "lines": ("file", "line"), "units": ("id",), "stages": ("name",)}
CLOCK = 0.5                         # how much the clock alone was seen to change the energy of the same work, on the one chip where it was tried (an Apple M3)
EVEN = 0.02                         # how far apart numbers that say the same thing may be
NEAR = 0.03                         # clocks this near to each other count as one
AGAIN = 0.1                         # how far apart the same work can come out at about one clock when it is run again later: 4% was seen at 3.6 GHz, 7% at 2.1 with and without Low Power Mode


def kind(e) -> str:
    """How far the total can be trusted, also for a record from before `kind`."""
    return e.get("kind") or FROM.get(e.get("source"), "modelled")


def of(joules, seconds, kind, source, covers, causes=(), lines=(), units=(), stages=(), idle=None, peak=None, **more) -> dict:
    """A total with everything that follows from it by arithmetic. With `causes`, what they and `idle` don't account for becomes `unexplained`.

    `idle` is `{joules, kind, why}`; `peak` is watts; `more` is any other field of the shape, such as low, high, parts, clock, throttle, model or notes.
    """
    e = {"joules": joules, "kind": kind, "source": source, "covers": covers, "seconds": seconds,
         "watts": {"average": joules / seconds if seconds else None, "peak": peak, "kind": kind}, "delay": joules * seconds if seconds else None}
    for name, rows in (("causes", causes), ("lines", lines), ("units", units), ("stages", stages)):
        if rows:
            e[name] = sorted(rows, key=lambda r: -r["joules"]) if name in ("causes", "lines") else list(rows)
    if idle:
        e["idle"] = idle
    if causes or idle:
        e["unexplained"] = max(0.0, joules - sum(c["joules"] for c in causes) - (idle["joules"] if idle else 0.0))
    e.update({k: v for k, v in more.items() if v is not None})
    return e


def unknown(needs, covers="") -> dict:
    """No number, and what would be needed to have one."""
    return {"joules": None, "kind": "unknown", "source": None, "covers": covers, "needs": needs}


def metric(e, steady=False) -> dict | None:
    """An `energy` as a cost, in the shape of a record's `metric`, so that what compares times can compare energy. None when it isn't known.
    With `steady`, the energy at one clock where it is given: that is the one to hold against another run's."""
    if not e or e.get("joules") is None:
        return None
    s = e.get("steady") if steady else None
    if s:
        return {"name": f"energy at {s['hz'] / 1e9:.2f} GHz", "unit": "J", "value": s["joules"], "low": s["low"], "high": s["high"], "samples": 3, "source": s["kind"]}
    needs = {"needs": e["steady_needs"]} if steady and e.get("steady_needs") else {}
    ranged = "low" in e and "high" in e
    return {"name": "energy", "unit": "J", "value": e["joules"], "low": e["low"] if ranged else e["joules"], "high": e["high"] if ranged else e["joules"], "samples": 3 if ranged else 1, "source": kind(e), **needs}


def near(a, b) -> bool:
    """Whether two `energy` were counted at about the same clock. Then what was counted is compared, without a model in between."""
    c, d = (((e or {}).get("clock") or {}).get("hz") for e in (a, b))
    return bool(c and d and abs(c / d - 1) <= NEAR)


def compare(a, b) -> dict:
    """What happened to the energy from one record's `energy` to another's: before, after, ratio, verdict (less, more, unclear, unknown) and why."""
    c, d = (((e or {}).get("clock") or {}).get("hz") for e in (a, b))
    level = near(a, b)
    one = bool(a and b and a.get("steady") and b.get("steady") and a["steady"]["hz"] == b["steady"]["hz"] and not level)
    x, y = metric(a, one), metric(b, one)
    out = {"before": x, "after": y, "ratio": None, "verdict": "unknown"}
    if not x or not y:
        needs = next((e["needs"] for e in (a, b) if e and e.get("needs")), None)
        return {**out, "why": f"The energy of {'both' if not x and not y else 'one of them'} isn't known." + (f" It would take {needs}." if needs else "")}
    if (kind(a), a.get("covers")) != (kind(b), b.get("covers")):
        return {**out, "why": f"The energies count different things: {SAY[kind(a)]}, {a.get('covers')}; then {SAY[kind(b)]}, {b.get('covers')}."}
    if not x["low"] or not y["low"]:
        return {**out, "why": "The energy is too small to compare."}
    out["ratio"] = r = {"value": y["value"] / x["value"], "low": y["low"] / x["high"], "high": y["high"] / x["low"]}
    if min(x["samples"], y["samples"]) < 3:
        return {**out, "verdict": "unclear", "why": "Each energy is from one run, so the noise isn't known."}
    if c and d and not one and not level:               # a faster clock needs a higher voltage, so the same work costs more: about in proportion, on the chips measured so far
        out["at_one_clock"] = r["value"] * c / d
        needs = next((f" To take both to one clock it needs {e['steady_needs']}." for e in (a, b) if e.get("steady_needs")), "")
        if min(r["low"], r["low"] * c / d) <= 1 <= max(r["high"], r["high"] * c / d):
            return {**out, "verdict": "unclear", "why": f"The clock was {c / 1e9:.3g} GHz, then {d / 1e9:.3g}, which alone changes the energy of the same work by about as much.{needs}"}
        if abs(1 - r["value"]) < CLOCK:
            return {**out, "verdict": "unclear", "why": f"The clock was {c / 1e9:.3g} GHz, then {d / 1e9:.3g}. That alone can change the energy of the same work by up to {CLOCK:.0%}.{needs}"}
    if level and abs(1 - r["value"]) < AGAIN:
        return {**out, "verdict": "unclear", "why": f"The difference in energy is under {AGAIN:.0%}, and the same work can differ that much when it is run again."}
    if r["low"] <= 1 <= r["high"] or abs(1 - r["value"]) < EVEN:
        return {**out, "verdict": "unclear", "why": "The difference in energy is inside the noise."}
    return {**out, "verdict": "less" if r["value"] < 1 else "more", "why": "The energies of the two don't overlap" + (f", both taken to {a['steady']['hz'] / 1e9:.3g} GHz." if one else ".")}


def warning(ratio, got) -> str | None:
    """What to say when time and energy went opposite ways. `ratio` is the new time over the old; `got` is from `compare` or has its `ratio` and `verdict`."""
    r = (got or {}).get("ratio")
    if not ratio or not r or got["verdict"] == "unknown" or got["verdict"] == "unclear" and abs(1 - r["value"]) < 0.1:
        return None
    sure = "" if got["verdict"] != "unclear" else " That is from too few runs, or too close, to be sure."
    if ratio < 0.98 and r["value"] > 1 + EVEN:
        return f"It takes less time but more energy: {r['value']:.3g}x the energy, at {r['value'] / ratio:.3g}x the power.{sure}"
    if ratio > 1.02 and r["value"] < 1 - EVEN:
        return f"It takes less energy but more time: {r['value']:.3g}x the energy in {ratio:.3g}x the time.{sure}"
    return None


def ranked(rec) -> dict | None:
    """The record as if energy were its cost: causes, lines and the metric are those of its energy, so that all that ranks time can rank energy.
    None when its energy isn't split into causes. What was predicted for time says nothing about energy, so no prediction is kept."""
    e = rec.get("energy") or {}
    total = e.get("joules")
    if not total or not e.get("causes"):
        return None
    was = {c["id"]: c for c in rec["causes"]}
    causes = [{"id": c["id"], "share": min(1.0, c["joules"] / total), "source": c["kind"], "evidence": re.sub(r" \([\d.]+% of the time\)", "", was[c["id"]]["evidence"]) if c["id"] in was else "seen in the energy only"} for c in e["causes"]]
    lines = [{"function": "", **next((l for l in rec["lines"] if (l["file"], l["line"]) == (x["file"], x["line"])), {}), "file": x["file"], "line": x["line"], "share": min(1.0, x["joules"] / total), "source": x["kind"],
              "causes": x.get("causes") or []} for x in e.get("lines") or []]
    advice = [{**a, "predicted": None, "at_most": None} for a in rec["advice"]]
    left = (e.get("unexplained") or 0.0) / total
    return {**rec, "metric": metric(e), "causes": causes, "lines": lines, "unexplained": left, "advice": advice, "limit": None, "stages": [], "moves": [], "operations": [], "units": []}


def amount(j) -> str:
    """Joules in words, small ones in smaller units."""
    if j is None:
        return "not known"
    for unit, by in (("J", 1), ("mJ", 1e3), ("uJ", 1e6)):
        if j * by >= 1:
            return f"{j * by:,.0f} {unit}" if j * by >= 1000 else f"{j * by:.3g} {unit}"
    return f"{j * 1e9:.3g} nJ"


def said(e) -> list[str]:
    """An `energy` as sentences: the total first, then power, idle, what is unexplained, the clock and what the shares rest on."""
    if kind(e) == "unknown":
        return [f"Not known here. It would take {e['needs']}."]
    j, out = e["joules"], []
    first = f"{amount(j)}, {SAY[kind(e)]}"
    if "low" in e and "high" in e and e["high"] > e["low"]:
        first += f" ({amount(e['low'])} to {amount(e['high'])})"
    w = e.get("watts") or {}
    if w.get("average") is not None:
        first += f"; {w['average']:.3g} W on average" + (f", {w['peak']:.3g} W at most" if w.get("peak") is not None else "")
    if e.get("fast") is not None and j:
        first += f"; {e['fast'] / j:.0%} of it on the fast cores"
    if e.get("wakeups") is not None:
        first += f"; {e['wakeups']:,} wake-ups by interrupts"
    out.append(first + ".")
    if e.get("covers"):
        out.append(f"It is {e['covers']}.")
    if e.get("idle") and j:
        out.append(f"{e['idle']['joules'] / j:.0%} of it is idle power: {e['idle']['why']}.")
    if e.get("causes") is not None and e.get("unexplained") and j:
        out.append(f"{e['unexplained'] / j:.0%} of it isn't explained.")
    out += [f"{p['name'][0].upper()}{p['name'][1:]}: {amount(p['joules'])}, {SAY[p['kind']]}." for p in e.get("parts") or [] if not p["shared"]]
    c = e.get("clock")
    if c:
        out.append(f"The clock was {c['hz'] / 1e9:.3g} GHz" + (f" of at most {c['most'] / 1e9:.3g}" if c["most"] else "") + ".")
    s = e.get("steady")
    if s:
        out.append(f"Taken to {s['hz'] / 1e9:.3g} GHz, to compare with other runs, it is {amount(s['joules'])} ({amount(s['low'])} to {amount(s['high'])}).")
    if e.get("throttle"):
        out.append(f"The hardware held its clock back: {', '.join(e['throttle'])}.")
    m = e.get("model")
    if m:
        out.append(f"The shares come from a model, {m['name']}" + (f", {m['error']:.0%} off on {m['tested']}" if m["error"] is not None else f"; {m['tested']}") + ".")
    return out + list(e.get("notes") or [])


def problems(e, rec=None) -> list[str]:
    """What is wrong with an `energy`, in words. Records from before `kind` pass."""
    bad = []

    def num(where, v, lo=0.0, hi=math.inf):
        if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) or not lo <= v <= hi:
            bad.append(f"energy.{where} must be a number from {lo:g} to {hi:g}, not {v!r}")
            return 0.0
        return v

    def has(where, d, *keys):
        if not isinstance(d, dict):
            bad.append(f"energy.{where} must be an object")
            return False
        gone = [k for k in keys if k not in d]
        bad.extend(f"energy.{where}.{k} is missing" for k in gone)
        return not gone

    def trust(where, d, of=KINDS[:3]):
        if d.get("kind") not in of:
            bad.append(f"energy.{where} kind must be one of {', '.join(of)}")
    if kind(e) not in KINDS:
        return [f"energy.kind must be one of {', '.join(KINDS)}"]
    if kind(e) == "unknown":
        if e.get("joules") is not None:
            bad.append("energy.joules must be null when its kind is unknown")
        if not e.get("needs"):
            bad.append("energy.needs is missing: say what would be needed to know it")
        return bad
    bad += [f"energy.{k} is missing" for k in ("joules", "source", "covers") if k not in e]
    if bad:
        return bad
    total = num("joules", e["joules"])
    most = total * 1.001
    if e.get("fast") is not None:
        num("fast", e["fast"], 0, most)
    if e.get("wakeups") is not None:
        num("wakeups", e["wakeups"])
    if "low" in e or "high" in e:
        if not num("low", e.get("low")) <= total * 1.000001 or not total <= num("high", e.get("high")) * 1.000001:
            bad.append("energy needs low <= joules <= high")
    s = e.get("steady")
    if s is not None and has("steady", s, "joules", "low", "high", "hz", "kind"):
        trust("steady", s)
        if not num("steady.low", s["low"]) <= num("steady.joules", s["joules"]) <= num("steady.high", s["high"]) or not num("steady.hz", s["hz"]):
            bad.append("energy.steady needs low <= joules <= high and a clock")
    seconds = num("seconds", e["seconds"]) if e.get("seconds") is not None else 0
    w = e.get("watts")
    if w is not None and has("watts", w, "average", "peak"):
        trust("watts", w)
        if w["average"] is not None and seconds and abs(num("watts.average", w["average"]) * seconds - total) > EVEN * total + 1e-12:
            bad.append("energy.watts.average isn't joules over seconds")
        if w["peak"] is not None and w["average"] is not None and num("watts.peak", w["peak"]) < w["average"] * (1 - EVEN):
            bad.append("energy.watts.peak is under the average")
    if e.get("delay") is not None and abs(num("delay", e["delay"]) - total * seconds) > EVEN * total * seconds + 1e-12:
        bad.append("energy.delay isn't joules times seconds")
    known = 0.0
    if e.get("idle") is not None and has("idle", e["idle"], "joules", "kind", "why"):
        trust("idle", e["idle"])
        known += num("idle.joules", e["idle"]["joules"], 0, most)
    import record                       # late: it loads this
    for name, keys in LISTS.items():
        rows, seen, sums = e.get(name), set(), 0.0
        if rows is None:
            continue
        if not isinstance(rows, list):
            bad.append(f"energy.{name} must be a list")
            continue
        for i, r in enumerate(rows):
            w = f"{name}[{i}]"
            if not has(w, r, *keys, "joules", "kind"):
                continue
            trust(w, r)
            j = num(f"{w}.joules", r["joules"], 0, most)
            sums += j if r.get("parent") is None else 0
            at = tuple(r[k] for k in keys)
            if at in seen:
                bad.append(f"energy.{w} is there twice")
            seen.add(at)
            if name == "causes" and r["id"] not in record.CAUSES:
                bad.append(f"energy.{w}: {r['id']!r} is unknown")
            if name == "lines" and r["kind"] == "measured":
                bad.append(f"energy.{w} can't be measured: no meter sees a line, so its share comes from a model")
            if name in ("units", "stages") and rec is not None and r[keys[0]] not in [x.get(keys[0]) for x in rec.get(name) or []]:
                bad.append(f"energy.{w} must be one of the record's {name}")
        if sums > total * 1.005 + 1e-12:
            bad.append(f"energy.{name} add up to {sums:.4g} J, more than the {total:.4g} J there are")
        known += sums if name == "causes" else 0
    if e.get("causes") is not None or e.get("idle") is not None:
        left = num("unexplained", e.get("unexplained"))
        if abs(known + left - total) > 0.005 * total + 1e-12:
            bad.append(f"energy: causes, idle and unexplained add up to {known + left:.4g} J, not {total:.4g} J")
    for i, p in enumerate(e.get("parts") or []):
        if has(f"parts[{i}]", p, "name", "joules", "kind", "shared"):
            trust(f"parts[{i}]", p)
            num(f"parts[{i}].joules", p["joules"])      # one that is shared holds other programs' too, so it can be more than the total
    c = e.get("clock")
    if c is not None and has("clock", c, "hz", "most", "kind"):
        trust("clock", c)
        num("clock.hz", c["hz"])
    if e.get("throttle") is not None and not isinstance(e["throttle"], list):
        bad.append("energy.throttle must be a list of reasons, or null when it isn't known")
    m = e.get("model")
    if m is not None and has("model", m, "name", "error", "tested"):
        if m["error"] is not None:
            num("model.error", m["error"])
    if m is None and any(r.get("kind") == "modelled" for n in LISTS for r in e.get(n) or [] if isinstance(r, dict)):
        bad.append("energy.model is missing: say which model the modelled shares come from, and its error")
    return bad
