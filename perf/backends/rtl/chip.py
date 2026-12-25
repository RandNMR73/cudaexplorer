"""The chip designer: one accelerator (designs/abacus) in many versions, on a matrix multiply of any size. docs/CHIP.md.

    chip run WORK [NAME=VALUE ...]                  build this version, run it, say why it is as slow as it is
    chip compare WORK VERSION VERSION ...           several versions on the same work; the others are held against the first
    chip sweep WORK NAME [NAME=VALUE ...]           every value of one parameter (--values 4,8,16), and where more stops helping
    chip show [NAME=VALUE ...]                      the parameters, what each can be, and what this version is made of
    chip commands WORK [NAME=VALUE ...]             the list of commands the chip is given. Nothing runs
    chip source [FILE]                              the Verilog
    chip open [WORK [NAME=VALUE ...]]               the page

WORK is MxKxN, such as 64x64x64, for C (M x N) = A (M x K) x B (K x N). A VERSION is NAME=VALUE,NAME=VALUE, or `default`.
--json gives data instead of text. `python3 explorer.py rtl` follows the newest run cycle by cycle: rtl rows last 0 160.
"""
from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
import webbrowser
from pathlib import Path

from . import build, design, explain, view

NAME = "abacus"
EXPLORER = Path(__file__).resolve().parents[3] / "explorer.py"
HELPS = 0.05                    # a step of a sweep that saves less of the cycles than this doesn't count as help
LESS_IS_MORE = {"MEM_LATENCY"}  # the parameters where the better hardware has the smaller number
LATENCIES = [1, 10, 20, 40, 80, 160, 320]
SAME = "The cycles are exact for this design in simulation. They are not a measurement of a chip, and say nothing of its clock speed, power or area."


# --- versions and work ---

def params() -> dict:
    return design.load(NAME).get("PARAMS")


def full(settings) -> dict:
    """Every parameter's value, with these in place of the defaults. Refuses what can't be built, saying why."""
    known, out = params(), {}
    for k, v in (settings or {}).items():
        name = str(k).upper()
        if name not in known:
            raise ValueError(f"There is no parameter {k}. There are: {', '.join(known)}.")
        out[name] = v
    return design.load(target(out)).settings()


def target(settings) -> str:
    """The version's name for the RTL tools. Parameters at their default are left out, so that one version has one name and is built once."""
    known = params()
    for k, v in settings.items():
        if isinstance(v, bool) or not isinstance(v, int):
            raise ValueError(f"{k} must be a whole number, not {v!r}.")
    return NAME + design.tail({k: v for k, v in settings.items() if v != known[k]["default"]})


def sizes(work) -> tuple:
    """(M, K, N) from "64x64x64" or a list."""
    if isinstance(work, str):
        got = re.fullmatch(r"\s*(\d+)\s*[x×, ]\s*(\d+)\s*[x×, ]\s*(\d+)\s*", work)
        if not got:
            raise ValueError(f"{work!r} should be MxKxN, such as 64x64x64.")
        work = [int(x) for x in got.groups()]
    if not isinstance(work, (list, tuple)) or len(work) != 3 or any(isinstance(v, bool) or not isinstance(v, int) for v in work):
        raise ValueError("The work is three whole numbers: M, K and N.")
    return tuple(work)


def planned(work, settings) -> dict:
    """The commands for this work on this version. Refuses work that doesn't fit."""
    s = full(settings)
    return sys.modules[design.load(NAME).module.__name__ + ".tiler"].plan(*sizes(work), s)


def made_of(s) -> list:
    """What a version consists of, counted from its parameters: [{what, n, unit, how}]. Counts, not an area."""
    g, ends = s["GRID"], s["OVERLAP"] * (s["GRID"] ** 2 + s["GRID"] * (s["GRID"] + 1) // 2)
    return [{"what": "Multipliers", "n": g * g, "unit": "", "how": f"{g} x {g}, 8 x 8 bits each"},
            {"what": "Scratchpad", "n": s["PAD_KB"] * 8192, "unit": "bits", "how": f"{s['BANKS']} bank{'s' if s['BANKS'] > 1 else ''} of {s['PAD_KB'] * 1024 // g // s['BANKS']:,} rows of {g} bytes, one port each"},
            {"what": "Sum registers", "n": 2 * 32 * g * g, "unit": "bits", "how": "a 32-bit sum in each unit, and one more to hold it while it goes out"},
            {"what": "Registers for numbers on their way", "n": 20 * g * g + 10 * g * (g + 1) + 8 * g + ends, "unit": "bits",
             "how": "in each unit and in the delay lines at the edges" + (f"; {ends:,} of the bits are OVERLAP's, to mark a tile's last step" if ends else "") + ". Control registers aren't counted"}]


def registers(r) -> int:
    """Bits of the registers that made_of counts."""
    return sum(x["n"] for x in r["made_of"] if x["what"].startswith(("Sum registers", "Registers")))


def state() -> dict:
    d = design.load(NAME)
    try:
        ready, why = bool(build.version()), ""
    except build.Unavailable as err:
        ready, why = False, str(err)
    t = sys.modules[d.module.__name__ + ".tiler"]
    return {"ready": ready, "why": why, "title": d.get("TITLE"), "about": d.get("ABOUT"), "note": SAME, "most": t.MOST, "most_steps": t.MOST_STEPS, "less_is_more": sorted(LESS_IS_MORE),
            "params": {k: {**p, "values": p.get("values") or LATENCIES, "any": "values" not in p} for k, p in params().items()},
            "sources": [{"name": f.name, "text": f.read_text()} for f in d.source_files()]}


# --- a run ---

def run(work, settings=None) -> dict:
    """Build, simulate, check the product, and account for every cycle. A wrong product is an error: it has no timing."""
    m, k, n = sizes(work)
    s = full(settings)
    planned((m, k, n), s)                                               # refuse before anything is built
    folder = build.home() / "page"
    folder.mkdir(parents=True, exist_ok=True)
    file = folder / f"{m}x{k}x{n}.matmul"
    text = f"# C ({m} x {n}) = A ({m} x {k}) x B ({k} x {n}). A and B are int8, C is int32.\nmatmul {m} {k} {n}\n"
    if not file.exists() or file.read_text() != text:
        file.write_text(text)
    note = explain.run(file, target=target(s))
    if not note["done"]:
        raise build.Failed(f"It had not finished after {note['cycles']:,} cycles, the most this follows. Use smaller matrices or a faster memory.")
    if note["wrong"]:
        raise build.Failed(f"The product is wrong, so there is no timing. {note['wrong']} To look into it: python3 explorer.py rtl open {note['id']}")
    return summary(note)


def summary(note) -> dict:
    """What the page, the terminal and an agent get of a run. Every number is counted from the simulated cycles unless it says otherwise."""
    d = design.load(note["design"])
    s, a, cycles = d.settings(), explain.accounted(note), note["cycles"]
    rec, got = explain.record_of(note), explain.split(note, a)
    w = tuple(note["inputs"][x] for x in "MKN")
    grid = s["GRID"]
    reasons = sorted(({"cause": c, "detail": detail, "cycles": round(x, 1), "share": round(x / cycles, 6)} for c, by in got["causes"].items() for detail, x in by.items()),
                     key=lambda r: -r["share"])
    units = {u["id"]: u for u in rec["units"]}
    moves = [{k: x[k] for k in ("from", "to", "bytes", "busy")} | {"most": m["most"]} for x, m in zip(rec["moves"], (m for m in a.moves if m["bytes"]))]
    once = sum(-(-x // grid) for x in (w[0], w[2])) * w[1] * grid
    loaded = next((x["bytes"] for x in moves if x["to"] == "scratchpad"), 0)
    rule = {f"0:{g}:{i}": {"cause": r["cause"], "detail": r["detail"]} for g, key in ((1, "waits"), (2, "idle")) for i, r in enumerate(d.get("ISSUE")[key])}
    kinds, pieces = [{"cause": "compute", "detail": "a step of a multiply"}], []
    for p in view.strip(note, 480)[0]["pieces"]:
        x = kinds[0] if p == "work" else rule.get(p, {"cause": None, "detail": "unexplained"})
        if x not in kinds:
            kinds.append(x)
        pieces.append(kinds.index(x))
    out = {"id": note["id"], "source": "simulated", "work": w, "settings": s, "changed": d.values, "target": note["target"], "name": rec["target"]["name"], "cycles": cycles,
           "multiplies": w[0] * w[1] * w[2], "used": round(w[0] * w[1] * w[2] / (grid * grid * cycles), 6), "commands": len(note["rows"]), "main_cause": max(rec["causes"], key=lambda c: c["share"])["id"],
           "reasons": reasons, "unexplained": rec["unexplained"], "limits": sorted(({"cycles": round(x["count"], 1), "reason": x["reason"]} for x in a.limits), key=lambda x: -x["cycles"]),
           "units": [units[u] for u in ("grid", "data mover", "scratchpad", "main memory", "commands")],
           "grid": [round(units[f"unit {r},{c}"]["busy"] * cycles) for r in range(grid) for c in range(grid)], "banks": [units[f"bank {b}"]["busy"] for b in range(s["BANKS"])],
           "moves": moves, "fetched": {"loaded": loaded, "once": once}, "made_of": made_of(s), "timeline": {"kinds": kinds, "pieces": pieces}, "caveats": [SAME, *d.get("NOTES")]}
    out["tries"], out["answer"] = tries(out), said(out)
    return out


def loss(r) -> dict | None:
    """The largest reason why multipliers stood still."""
    return next((x for x in r["reasons"] if x["cause"] != "compute"), None)


def said(r) -> str:
    worst = loss(r)
    out = f"The multipliers work {r['used']:.0%} of the time."
    if worst and worst["share"] >= 0.01:
        out += f" The largest loss is {worst['share']:.0%}: {worst['detail']}."
    return out


def tries(r) -> list:
    """For each large reason, the change to this version that goes at it: [{cause, share, why, set}]. `set` is None when no parameter does."""
    s, known, out = r["settings"], params(), []

    def next_to(name, up=True):
        v = known[name]["values"]
        i = v.index(s[name]) + (1 if up else -1)
        return {name: v[i]} if 0 <= i < len(v) else None
    again = r["fetched"]["loaded"] > r["fetched"]["once"]
    loads = [x for x in r["reasons"] if x["cause"] in ("memory", "transfer") and "sums" not in x["detail"]]
    # A load behind a multiply spends its latency unseen, and the grid then waits for its last rows: those cycles are named after the rows
    late = sum(c["share"] for u in r["units"] if u["id"] == "data mover" for c in u["causes"] if "first bytes" in c["detail"])
    moving = next((m["busy"] for m in r["moves"] if m["to"] == "scratchpad"), 0)
    if sum(x["share"] for x in loads) >= 0.05 and late > 0.25 * (late + moving) and s["MEM_LATENCY"] > 1:
        out.append({"cause": loads[0]["cause"], "share": round(sum(x["share"] for x in loads), 6), "set": {"MEM_LATENCY": max(1, s["MEM_LATENCY"] // 2)},
                    "why": f"{late / (late + moving):.0%} of the loads' time is waiting for first bytes. Behind a multiply it isn't seen, but it makes each load end later"})
    for x in r["reasons"]:
        d, change, why = x["detail"], None, None
        if x["cause"] == "compute" or x["share"] < 0.05:
            continue
        if x["cause"] in ("memory", "transfer") and "sums" not in d and again and next_to("PAD_KB"):
            change, why = next_to("PAD_KB"), f"panels are loaded {r['fetched']['loaded'] / r['fetched']['once']:.1f} times over; a larger scratchpad keeps more of them"
        elif "aren't ready to go" in d:
            why = f"a tile's sums take {s['GRID']} cycles until their first row is whole, and the next tile has fewer steps than that: a larger K hides it, or a smaller GRID"
        elif "still going out" in d and x["cause"] == "transfer":
            why = "each tile's sums need a cycle for each row in the one data mover, and the tile has few steps: a larger K hides it"
        elif "latency" in d:
            change, why = {"MEM_LATENCY": max(1, s["MEM_LATENCY"] // 2)} if s["MEM_LATENCY"] > 1 else None, "each load waits this long once, however large it is"
        elif "bandwidth" in d:
            change, why = next_to("MEM_BW"), "bytes come and go at the memory's full width"
        elif x["cause"] == "transfer":
            why = "the mover takes one row a cycle, whatever the memory gives: this would need a second mover or a wider row"
        elif x["cause"] == "sharing":
            change, why = {"BANKS": 4} if s["BANKS"] < 4 else None, "with 4 banks A, B and the panel being loaded each have their own port"
        elif x["cause"] == "dependency":
            change = None if s["OVERLAP"] else {"OVERLAP": 1}
            why = f"a tile's last step takes {2 * s['GRID'] - 1} cycles to cross the grid, however long the tile is" + ("" if s["OVERLAP"] else "; with OVERLAP the next tile starts right behind it")
        elif x["cause"] == "divergence":
            why = f"M or N isn't a multiple of {s['GRID']}, so tiles at the edge leave units without numbers"
        elif x["cause"] == "frontend":
            why = "tiles are so short that starting commands shows"
        if change:
            try:
                full({**s, **change})
            except ValueError:
                change = None
        if not why or any(change and o["set"] == change for o in out):
            continue
        out.append({"cause": x["cause"], "share": x["share"], "why": why, "set": change})
    return out


def compare(work, versions) -> list:
    """Several versions on the same work. Each product is checked, so they all did the same."""
    every = [full(v) for v in versions]                                 # refuse a wrong one before the first is built
    for s in every:
        planned(work, s)
    return [run(work, s) for s in every]


def values_of(name, given=None) -> list:
    if name not in params():
        raise ValueError(f"There is no parameter {name}. There are: {', '.join(params())}.")
    v = sorted(set(given or params()[name].get("values") or LATENCIES), reverse=name in LESS_IS_MORE)
    if len(v) < 2:
        raise ValueError("A sweep needs two values or more.")
    return v


def sweep(work, name, settings=None, given=None, each=lambda point: None) -> dict:
    """Every value of one parameter on the same work, from the least hardware to the most. One that can't be built or run is there with the reason."""
    name, points = name.upper(), []
    for v in values_of(name, given):
        try:
            r = run(work, {**(settings or {}), name: v})
            points.append({"value": v, "cycles": r["cycles"], "least": r["limits"][0]["cycles"], "used": r["used"], "loss": loss(r), "multipliers": r["settings"]["GRID"] ** 2, "id": r["id"], "error": None})
        except (ValueError, build.Failed) as err:
            points.append({"value": v, "cycles": None, "error": str(err)})
        each(points[-1])
    return {"work": sizes(work), "param": name, "settings": {k: v for k, v in full({**(settings or {})}).items() if k != name}, "source": "simulated", "points": points, "stops": stops(points)}


def stops(points) -> dict | None:
    """Where more stops helping: the last value whose step from the one before saved HELPS of the cycles, and what the grid mostly waits for there."""
    good = [p for p in points if p["cycles"]]
    if len(good) < 2:
        return None
    at = max((i for i in range(1, len(good)) if good[i]["cycles"] <= good[i - 1]["cycles"] * (1 - HELPS)), default=0)
    best = min(good, key=lambda p: p["cycles"])
    return {"value": good[at]["value"], "last": at == len(good) - 1, "cycles": good[at]["cycles"], "times": round(good[0]["cycles"] / good[at]["cycles"], 3), "from": good[0]["value"], "best": best["value"],
            "best_cycles": best["cycles"], "step": {"from": good[-2]["value"], "to": good[-1]["value"], "times": round(good[-2]["cycles"] / good[-1]["cycles"], 3)}, "loss": good[at]["loss"]}


# --- the terminal ---

def version_of(text) -> dict:
    out = {}
    for x in [] if text == "default" else text.split(","):
        k, eq, v = x.partition("=")
        if not eq or not re.fullmatch(r"-?\d+", v):
            raise ValueError(f"{x!r} should be NAME=VALUE, such as GRID=16.")
        out[k.upper()] = int(v)
    return out


def words(s) -> str:
    return " ".join(f"{k}={v}" for k, v in s.items())


def show_run(r) -> str:
    out = [r["answer"], "", f"{r['cycles']:,} cycles, simulated, for {r['multiplies']:,} multiplies ({' x '.join(map(str, r['work']))}). The product is right.", words(r["settings"]), "",
           "What the grid did in each cycle"]
    out += [f"  {x['share']:>6.1%}  {x['cycles']:>11,.0f}  {x['cause']:<11}{x['detail']}" for x in r["reasons"]] + [f"  {r['unexplained']:>6.1%}  {r['unexplained'] * r['cycles']:>11,.0f}  unexplained"]
    out += ["", "The least it could take"] + [f"  {x['cycles']:>11,.0f} cycles  {x['reason']}" for x in r["limits"]]
    out += ["", "Units"] + [f"  {u['id']:<12} busy {u['busy']:>4.0%}" + "".join(f", {c['share']:.0%} {c['detail']}" for c in u["causes"][:3] if "detail" in c) for u in r["units"]]
    out += [f"  {'banks':<12} busy {' '.join(f'{b:.0%}' for b in r['banks'])}"]
    out += ["", "Bytes moved"] + [f"  {m['bytes']:>11,}  {m['from']} to {m['to']}, busy {m['busy']:.0%}, at most {m['most']} a cycle" for m in r["moves"]]
    if r["fetched"]["loaded"] > r["fetched"]["once"]:
        out.append(f"  Panels were loaded {r['fetched']['loaded'] / r['fetched']['once']:.1f} times over: the scratchpad can't keep them all.")
    if r["tries"]:
        out += ["", "What to try"] + [f"  {t['share']:>4.0%}  {words(t['set']) if t['set'] else 'no parameter':<16} {t['why']}" for t in r["tries"]]
    return "\n".join([*out, "", *r["caveats"], f"Recording {r['id']}: python3 explorer.py rtl rows {r['id']} 0 160"])


def show_compare(got) -> str:
    first = got[0]
    names = [", ".join(f"{k}={v}" for k, v in r["changed"].items()) or "default" for r in got]
    wide = [max(12, len(n)) + 2 for n in names]
    causes = list(dict.fromkeys(x["cause"] for r in got for x in r["reasons"]))
    total = lambda r, c: sum(x["cycles"] for x in r["reasons"] if x["cause"] == c)              # noqa: E731
    rows = [("cycles, simulated", [f"{r['cycles']:,}" for r in got]), ("against the first", [f"{first['cycles'] / r['cycles']:.2f}x" for r in got]), ("multipliers", [f"{r['settings']['GRID'] ** 2:,}" for r in got]),
            ("register bits", [f"{registers(r):,}" for r in got]), ("working", [f"{r['used']:.0%}" for r in got]), ("bytes loaded", [f"{r['fetched']['loaded']:,}" for r in got]), ("cycles by reason", [""] * len(got)),
            *((f"  {c}", [f"{total(r, c):,.0f}" for r in got]) for c in causes), ("  unexplained", [f"{r['unexplained'] * r['cycles']:,.0f}" for r in got])]
    return "\n".join([" " * 20 + "".join(f"{n:>{w}}" for n, w in zip(names, wide)), *(f"{k:<20}" + "".join(f"{v:>{w}}" for v, w in zip(vs, wide)) for k, vs in rows), "", SAME])


def show_point(p, name) -> str:
    if p["error"]:
        return f"  {name}={p['value']:<5} {p['error']}"
    return f"  {name}={p['value']:<5} {p['cycles']:>11,} cycles  least {p['least']:>9,.0f}  working {p['used']:>4.0%}  " + (f"{p['loss']['share']:.0%} {p['loss']['detail']}" if p["loss"] else "")


def show_stops(got) -> str:
    x, name = got["stops"], got["param"]
    way = "down to" if name in LESS_IS_MORE else "up to"
    if not x:
        return "Too few of the values ran to say where it stops helping."
    if x["value"] == x["from"]:
        out = f"{name} doesn't matter here: no step from {x['from']} on saves {HELPS:.0%} of the cycles."
    elif x["last"]:                                                      # what the last step gave comes first: it may not have been worth it
        step = x["step"]
        out = f"The last step, {name} {step['from']} to {step['to']}, gave {step['times']:.2f}x" if step["from"] != x["from"] else f"{name}={x['value']} is {x['times']:.2f}x faster than {x['from']}"
        out += f" for {(step['to'] / step['from']) ** 2:.0f}x the multipliers" if name == "GRID" else ""
        out += f". {x['value']} is {x['times']:.2f}x faster than {x['from']}." if step["from"] != x["from"] else "."
    else:
        out = f"{name} helps {way} {x['value']}, {x['times']:.2f}x faster than {x['from']}. After that no step saves {HELPS:.0%} of the cycles."
    return out + (f" There the largest loss is {x['loss']['share']:.0%}: {x['loss']['detail']}." if x["loss"] else "")


def main(argv) -> int:
    p = argparse.ArgumentParser(prog="explorer.py chip", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter, usage="explorer.py chip COMMAND ...")
    sub = p.add_subparsers(dest="do", required=True, metavar="COMMAND")
    for name, first, rest in (("run", "work", "settings"), ("compare", "work", "versions"), ("sweep", "work", "settings"), ("show", None, "settings"), ("commands", "work", "settings"), ("source", None, "files"), ("open", None, "settings")):
        c = sub.add_parser(name)
        if first:
            c.add_argument(first)
        if name == "sweep":
            c.add_argument("param")
            c.add_argument("--values", help="such as 4,8,16")
        c.add_argument(rest, nargs="*")
        c.add_argument("--json", action="store_true")
        if name == "open":
            c.add_argument("--no-browser", action="store_true")
    a = p.parse_args(argv)
    try:
        return go(a)
    except (build.Unavailable, build.Failed, design.Wrong, LookupError, ValueError, OSError) as err:
        if isinstance(err, KeyError):
            raise
        raise SystemExit(str(err)) from err


def go(a) -> int:
    def give(data, text):
        print(json.dumps(data) if a.json else text)
        return 0

    def settings(texts):
        return {k: v for t in texts for k, v in version_of(t).items()}
    if a.do == "run":
        r = run(a.work, settings(a.settings))
        return give(r, show_run(r))
    if a.do == "compare":
        if len(a.versions) < 2:
            raise ValueError("Give two versions or more, such as: default GRID=16")
        got = compare(a.work, [version_of(v) for v in a.versions])
        return give(got, show_compare(got))
    if a.do == "sweep":
        given = [int(x) for x in a.values.split(",")] if a.values else None
        tell = (lambda pt: None) if a.json else lambda pt: print(show_point(pt, a.param.upper()), flush=True)
        values_of(a.param.upper(), given)
        planned(a.work, {})
        if not a.json:
            print(f"{a.param.upper()} on {a.work}, simulated")
        got = sweep(a.work, a.param, settings(a.settings), given, tell)
        return give(got, f"\n{show_stops(got)}\n{SAME}")
    if a.do == "show":
        s = full(settings(a.settings))
        return give({"settings": s, "params": params(), "made_of": made_of(s)},
                    "\n".join([design.load(NAME).get("ABOUT"), "", *(f"  {k + '=' + str(s[k]):<17} {q['about']}" + (f". {', '.join(map(str, q['values']))}" if "values" in q else "") for k, q in params().items()),
                               "", "Made of, counted from the parameters (not an area)", *(f"  {x['n']:>11,} {x['unit']:<5} {x['what']}: {x['how']}" for x in made_of(s))]))
    if a.do == "commands":
        got = planned(a.work, settings(a.settings))
        text = [sys.modules[design.load(NAME).module.__name__ + ".tiler"].text(c) for c in got["commands"]]
        return give({"commands": text}, "\n".join(f"{i:>6}  {t}" for i, t in enumerate(text)))
    if a.do == "source":
        files = [f for f in design.load(NAME).source_files() if not a.files or f.name in a.files]
        if not files:
            raise ValueError(f"There is no such file. There are: {', '.join(f.name for f in design.load(NAME).source_files())}.")
        return give({f.name: f.read_text() for f in files}, "\n".join(f.read_text() for f in files))
    work = sizes(a.settings[0]) if a.settings else None
    s = settings(a.settings[1:])
    full(s)
    started = subprocess.run([sys.executable, str(EXPLORER), "start"], capture_output=True, text=True, timeout=120)
    if started.returncode:
        raise SystemExit(started.stderr.strip())
    url = started.stdout.strip().rsplit("/cpu/", 1)[0] + "/chip/abacus.html" + (f"#w={'x'.join(map(str, work))}" + "".join(f"&{k}={v}" for k, v in s.items()) if work else "")
    print(json.dumps({"url": url}) if a.json else url)
    if not a.no_browser:
        webbrowser.open(url)
    return 0
