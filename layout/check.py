#!/usr/bin/env python3
"""Holds the data view against programs whose answers were written down first (planted/cases.json).

    python3 layout/check.py                    every program: the data it blames, the way out it names, what it turns down
    python3 layout/check.py --set held         only those
    python3 layout/check.py --fixed            also: the change really made. Its recorded run against the prediction, and both timed in turns
    python3 layout/check.py FILE...            only these
"""
from __future__ import annotations

import argparse
import json
import os
import statistics
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import layout_run as run  # noqa: E402

PLANTED = HERE / "planted"


def judge(case, doc):
    """What is wrong with an answer, in words. Empty: right."""
    bad = []
    top = next((o for o in doc["objects"] if o["id"]), None)
    names = [case["data"]] if isinstance(case.get("data"), str) else case.get("data") or []
    if names:
        if not top or top["name"] not in names:
            bad.append(f"it blames {top and top['name']}, not {' or '.join(names)}")
        elif case.get("type") and (top["type"] or "").split("::")[-1] != case["type"]:
            bad.append(f"it takes the type for {top['type']}")
        for f in case.get("fields", []):
            if top and top["fields"] and not any(x["name"] == f and x["reads"] + x["writes"] for x in top["fields"]):
                bad.append(f"it doesn't see {f} used")
    said = [n for n in doc["next"] if n["source"] == "modelled"]
    want = case.get("answer")
    if want is None and said:
        bad.append(f"it recommends {said[0]['id']} and should recommend nothing")
    if want and (not said or said[0]["id"] not in want):
        bad.append(f"it recommends {said[0]['id'] if said else 'nothing'}, not {' or '.join(want)}")
    if want and said and case.get("data") and said[0]["object"] not in names:
        bad.append(f"it wants {said[0]['object']} changed")
    for w in case.get("worse", []):
        t = next((t for t in doc["tried"] if t["id"] == w and t["name"] == case["data"]), None)
        if not t or t["verdict"] != "worse":
            bad.append(f"it doesn't turn down {w}" + (f" ({t['verdict']})" if t else ""))
    if case.get("blocked") and not (said and said[0]["try"].startswith("Don't change")):
        bad.append("it doesn't say that the layout can't be changed")
    for s in case.get("says", []):
        if not any(n["id"] == s for n in doc["next"]):
            bad.append(f"it doesn't say {s}")
    if case.get("sharing"):
        f = next((f for f in doc["fights"] if f["false"]), None)
        if not f:
            bad.append("no false sharing seen")
        else:
            sides = {f["mine"]["field"], f["theirs"]["field"]}
            if not sides <= set(case["fields"]):
                bad.append(f"it names {sides}")
            for t in case.get("threads", []):
                if not any(t in s["who"] for s in (f["mine"], f["theirs"])) and not any(t in s["who"] for g in doc["fights"] for s in (g["mine"], g["theirs"])):
                    bad.append(f"it doesn't name {t}")
        if "false sharing" not in doc["answer"]:
            bad.append("the answer doesn't say false sharing")
    return bad


def race(a, b, args=(), pairs=9):
    """Cycles of two programs, run in turns: (middle ratio b/a, lowest, highest)."""
    lib, got = run.tools(), []
    with tempfile.TemporaryDirectory(prefix="layout-") as tmp:
        for n in "ab":
            os.mkdir(f"{tmp}/{n}")
        progs = [run.build([str(p)], [], f"{tmp}/{n}/program", False, lib) for p, n in ((a, "a"), (b, "b"))]
        for k in range(pairs):
            c = {}
            for i in ((0, 1) if k % 2 else (1, 0)):
                run.run_it([progs[i], *args], tmp, {"LAYOUT_CYCLES": f"{tmp}/c"}, 60)
                c[i] = int(Path(tmp, "c").read_text().split()[0])
            got.append(c[1] / c[0])
    return statistics.median(got), min(got), max(got)


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("files", nargs="*")
    p.add_argument("--set", choices=["tuned", "held", "held again"])
    p.add_argument("--fixed", action="store_true")
    a = p.parse_args()
    cases = [c for c in json.loads((PLANTED / "cases.json").read_text())["programs"] if (not a.set or c["set"] == a.set) and (not a.files or c["file"] in a.files)]
    wrong = 0
    print(f"load {os.getloadavg()[0]:.0f} on {os.cpu_count()} cores")
    for c in cases:
        t = time.time()
        try:
            doc = run.use([PLANTED / c["file"]])
            bad = judge(c, doc)
        except run.Refused as e:
            doc, bad = None, [str(e)]
        wrong += bool(bad)
        print(f"{'NO' if bad else 'ok'}  {c['set']:<11}{c['file']:<14}{time.time() - t:5.1f} s  {doc['slower'] if doc else 0:>5}x slower  " + ("; ".join(bad) if bad else doc["answer"]))
        if a.fixed and c.get("fixed") and doc:
            after = run.use([PLANTED / c["fixed"]], whatif=False)
            goal = [t for t in doc["tried"] if t["id"] in (c.get("answer") or c.get("worse"))]
            goal = min(goal, key=lambda t: (t["id"] != (c.get("answer") or c["worse"])[0])) if goal else None
            if goal:
                kept = [d["recorded"] / d["accesses"] for d in (doc, after)]      # a sampled run counts only what it kept
                said, real = round(goal["all_l1_misses"][1] / kept[0]), round(after["misses"]["l1"] / kept[1])
                print(f"      {goal['id']}: first-cache misses {goal['all_l1_misses'][0] / kept[0]:,.0f}; predicted {said:,}, recorded with the change made {real:,} ({(said / max(real, 1) - 1) * 100:+.1f}%{', both sampled' if min(kept) < 1 else ''})"
                      + (f"; lines taken {goal['taken'][0]:,}, predicted {goal['taken'][1]:,}, recorded {after['misses']['taken']:,}" if goal["taken"][0] else ""))
            mid, lo, hi = race(PLANTED / c["file"], PLANTED / c["fixed"])
            good = (mid < 0.95) == c["faster"]
            wrong += not good
            print(f"      {'ok' if good else 'NO'}  measured, 9 pairs in turns: {mid:.2f} of the cycles ({lo:.2f} to {hi:.2f}), {'faster' if c['faster'] else 'not faster'} expected" + (f"; waits saved by the model: {goal['waits_saved'] * 100:.0f}% of the cycles" if goal else ""))
    print(f"{len(cases) - wrong if wrong <= len(cases) else 0} of {len(cases)} as written down" if not a.fixed else f"{wrong} wrong")
    return bool(wrong)


if __name__ == "__main__":
    raise SystemExit(main())
