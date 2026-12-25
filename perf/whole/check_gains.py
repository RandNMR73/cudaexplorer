"""Holds predicted gains against real ones: runs the experiments on each planted program, then really makes the line faster and times both versions.

    python3 perf/whole/check_gains.py                 every planted program (planted_gains/cases.json)
    python3 perf/whole/check_gains.py --only alone.c  one (repeatable)
    python3 perf/whole/check_gains.py --scaling       threads and sizes instead (planted_gains/scaling.json)
    --json FILE   also write every row, as it came out, after each program

The expected gains in cases.json were worked out by hand from the lengths of the work, before anything ran. A row is a hit when the prediction is within
5 points of the real gain (HIT, set before the first run). Both must be measured on a calm Mac: the load is printed with each program.

What the result decides, written down on 2026-12-25 before the second comparison ran: the size of a gain may be shown only if at least 7 of the 9 real fixes are hits
and that is more than time spent alone gets right. Otherwise an answer names the line and leaves the size out. The first comparison had 3 of 9, and time spent had 3 too.
"""
from __future__ import annotations

import argparse
import json
import os
import random
import statistics
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path[0] = str(HERE.parent)
from whole import causal, explain, scaling  # noqa: E402

PLANTED = HERE / "planted_gains"
HIT = 0.05
PAIRS = 7


def make(file, out, name="now", fixed=False, **faster) -> Path:
    exe = Path(out) / f"{Path(file).stem}-{name}"
    subprocess.run(["/usr/bin/clang", "-O2", "-g", *["-DFIXED"] * fixed, *(f"-DFASTER_{k}={v}" for k, v in faster.items()), str(PLANTED / file), "-o", str(exe)], check=True, capture_output=True)
    return exe


def line_of(file, mark) -> int:
    return next(i for i, x in enumerate((PLANTED / file).read_text().splitlines(), 1) if x.rstrip().endswith(f"// LINE {mark}"))


def real(before, after, tmp) -> dict:
    """The gain of the changed program: pairs in turn, whose order alternates, with nothing loaded into them. A disturbed run is made again, by the same rule
    as in the experiments."""
    starter, _ = causal.build()
    gains, best = [], {before: [], after: []}
    for i in range(PAIRS):
        got = {}
        for exe in ((before, after) if i % 2 else (after, before)):
            got[exe] = causal.calm(lambda: (explain.plain(starter, [str(exe)], tmp), None), best[exe])[0]["seconds"]      # noqa: B023 - called at once
        gains.append(1 - got[after] / got[before])
    return causal.spread(gains)


def one(case, tmp) -> dict:
    exe = make(case["file"], tmp)
    marks = {line_of(case["file"], m): m for m in case["gains"]}
    x = causal.experiment([str(exe)], wanted=[f"{case['file']}:{n}" for n in marks])
    got = {marks[r["line"]]: r for r in x["rows"]}
    rows = []
    for m, r in got.items():
        for c in r["curve"]:
            rows.append({"mark": m, "faster": c["faster"], "expected": case["gains"][m][str(c["faster"])], "predicted": c["gain"], "promised": c["promised"], "real": None})
    for m, s in case["fix"].items():
        fixed = make(case["file"], tmp, f"{m}{s}", **{m: s})
        row = next(r for r in rows if (r["mark"], r["faster"]) == (m, s))
        row["real"] = real(exe, fixed, tmp)
        row["hit"] = abs(row["predicted"]["value"] - row["real"]["value"]) <= HIT
    hottest = min(got, key=lambda m: got[m]["time_rank"])
    want = max(case["gains"], key=lambda m: max(case["gains"][m].values()))
    tied = [m for m in case["gains"] if max(case["gains"][m].values()) >= max(case["gains"][want].values()) - 0.01]
    first = max(got, key=lambda m: got[m]["best"]["gain"]["value"])
    return {"file": case["file"], "load": x["load"], "reliable": x["reliable"], "rows": rows, "time": {m: r["time"] for m, r in got.items()}, "hottest": hottest, "hottest_ok": case["most_time"] in (None, hottest),
            "first": first, "first_ok": first in tied, "answer": x["answer"], "overhead": x["baseline"]["value"] / x["alone"]}


def swept(case, tmp) -> dict:
    """One curve and, where there is one, that of the repaired program, each held against what was written down: a list of (what, came out, right)."""
    def ask(exe):
        return scaling.sweep([str(exe), "{n}"], case["over"], values=case["values"])

    def steep(x):
        return sorted(g["function"] for g in x["grows"] if g["steep"])
    x, said = ask(make(case["file"], tmp)), []
    if case["over"] == "threads":
        top = x["stops"][0] if x["stops"] else {"id": None, "share": 0, "where": None}
        said.append((f"what stops it most is {case['top_stop']}", f"{top['id']} {top['share']:.0%}", top["id"] == case["top_stop"]))
        if case.get("where"):
            at = top["where"] and top["where"]["function"]
            said.append((f"the line is in {case['where']}", str(at), at == case["where"]))
    else:
        for name, (low, high) in case["powers"].items():
            fit = next((g["fit"] for g in x["grows"] if g["function"] == name), None)
            said.append((f"{name} grows with a power from {low} to {high}", f"{fit['power']:.2f} ({fit['low']:.2f} to {fit['high']:.2f})" if fit else "not seen", bool(fit) and low <= fit["power"] <= high))
        said.append((f"steep: {', '.join(case['steep']) or 'none'}", ", ".join(steep(x)) or "none", steep(x) == case["steep"]))
    if "fixed_top_stop" in case or "fixed_steep" in case:
        y = ask(make(case["file"], tmp, "fixed", True))
        if case["over"] == "threads":
            v = y["points"][-1]["speedup"]["value"]
            said.append((f"repaired, {case['values'][-1]} threads are at least 3 times as fast as one", f"{v:.2f}", v >= 3))
        else:
            said.append((f"repaired, steep: {', '.join(case['fixed_steep']) or 'none'}", ", ".join(steep(y)) or "none", steep(y) == case["fixed_steep"]))
    return {"file": case["file"], "load": x["load"], "reliable": x["reliable"], "answer": x["answer"], "said": said}


def show(v) -> str:
    return f"{100 * v['value']:5.1f}% ({100 * v['low']:.1f} to {100 * v['high']:.1f})" if v else "-"


def keep(file, out):
    if file:
        Path(file).write_text(json.dumps(out, indent=1))


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--only", action="append")
    ap.add_argument("--scaling", action="store_true")
    ap.add_argument("--json", metavar="FILE")
    a = ap.parse_args(argv)
    out = []
    if a.scaling:
        for case in json.loads((PLANTED / "scaling.json").read_text()):
            if a.only and case["file"] not in a.only:
                continue
            with tempfile.TemporaryDirectory(prefix="perf-gains-") as tmp:
                got = swept(case, tmp)
            out.append(got)
            keep(a.json, out)
            print(f"{got['file']}  load {got['load']['before']:.1f} to {got['load']['after']:.1f}{'' if got['reliable'] else '  NOT RELIABLE: the Mac was busy'}\n  {got['answer']}")
            for want, came, right in got["said"]:
                print(f"  {'hit ' if right else 'MISS'}  expected: {want}; came out: {came}", flush=True)
        every = [r for g in out for *_, r in g["said"]]
        print(f"as expected: {sum(every)} of {len(every)}")
        return 0
    for case in json.loads((PLANTED / "cases.json").read_text()):
        if a.only and case["file"] not in a.only:
            continue
        with tempfile.TemporaryDirectory(prefix="perf-gains-") as tmp:
            got = one(case, tmp)
        out.append(got)
        keep(a.json, out)
        print(f"{got['file']}  load {got['load']['before']:.1f} to {got['load']['after']:.1f}{'' if got['reliable'] else '  NOT RELIABLE: the Mac was busy'}  with the library {got['overhead']:.2f} times as long")
        print(f"  hottest {got['hottest']} {'ok' if got['hottest_ok'] else 'WRONG'}, most to gain {got['first']} {'ok' if got['first_ok'] else 'WRONG'}\n  {got['answer']}")
        for r in got["rows"]:
            print(f"  {r['mark']:<8} {r['faster']}% faster  expected {100 * r['expected']:5.1f}%  predicted {show(r['predicted']):<24} by time spent {100 * r['promised']:5.1f}%" + (f"  real {show(r['real']):<24} {'hit' if r['hit'] else 'MISS'}" if r["real"] else ""), flush=True)
    tried = [r for g in out for r in g["rows"] if r["real"]]
    print(f"real fixes predicted within {HIT:.0%}: {sum(r['hit'] for r in tried)} of {len(tried)}; right line first: {sum(g['first_ok'] for g in out)} of {len(out)}; "
          f"by time spent alone: {sum(abs(r['promised'] - r['real']['value']) <= HIT for r in tried)} of {len(tried)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
