#!/usr/bin/env python3
"""Runs programs on a computer with a Tenstorrent card, over SSH, and explains or grades them here. See docs/PERF_TT.md.

    python3 perf/backends/tt/remote.py check HOST                       what is there; changes nothing
    python3 perf/backends/tt/remote.py run HOST PROGRAM.py[:OPERATION]  profile one program and say why it is slow
    python3 perf/backends/tt/remote.py grade HOST                       the planted programs, with the fixes proved in turns
    python3 perf/backends/tt/remote.py again FOLDER                     explain saved runs once more, without a card; never a grade

HOST is a name from your SSH config, or `here` on the computer that has the card. It copies the programs into one new temporary folder
there, runs them with tt-metal's profilers on, brings the logs back and deletes the folder. It installs nothing.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
import backends  # noqa: E402
import check  # noqa: E402
import cli  # noqa: E402
import record  # noqa: E402

tt = backends.load("tt")
from perf_backend_tt import explain, logs, run  # noqa: E402

FAKE = "STAND-IN: these logs come from a program that pretends to be a card. Nothing here is a measurement or a grade."


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("what", choices=("check", "run", "grade", "again"))
    ap.add_argument("where", metavar="HOST")
    ap.add_argument("program", nargs="?", metavar="PROGRAM[:OPERATION]")
    ap.add_argument("--python", default="python3", help="the Python there that can import ttnn")
    ap.add_argument("--setup", default="", help="a shell command to run first there, such as 'source ~/tt/bin/activate'")
    ap.add_argument("--keep", default=None, help="where the logs go here (perf-tt-runs)")
    ap.add_argument("--only", action="append", help="grade: one planted file (repeatable); such a run isn't a grade")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--stand-in", action="store_true", help=argparse.SUPPRESS)
    a = ap.parse_args(argv)
    if a.what == "again":
        return again(Path(a.where), a.json)
    keep = Path(a.keep or "perf-tt-runs")
    place = run.Place(None if a.where == "here" else a.where, a.python, a.stand_in, a.setup, keep)
    try:
        about, bad = place.check(), place.problems(a.program)
        if a.what == "check":
            print("\n".join(f"{k}: {v}" for k, v in about.items()))
        if bad:
            print("\n".join(bad), file=sys.stderr)
            return 2
        if a.what == "check":
            print("Ready. Next: python3 perf/backends/tt/remote.py grade " + a.where)
            return 0
        run.use(place)
        if a.stand_in:
            print(FAKE, file=sys.stderr)
        if a.what == "run":
            if not a.program:
                ap.error("run needs a program")
            path, function = cli.split(a.program)
            rec = backends.why(backends.Request(path=path, function=function), "tt")
            kept = cli.save(rec, {"file": str(path.resolve()), "function": function}, cli.sha(path)) if not a.stand_in else {"record": rec, "request": {"file": str(path), "function": function}, "file_sha256": None, "id": None, "when": 0}
            print(json.dumps(rec, indent=1) if a.json else cli.answer_text(kept))
            print(f"The logs are in {keep}.", file=sys.stderr)
            return 0
        got = check.grade("tt", a.only, say=(lambda *_: None) if a.json else print)
        got["where"], got["stand_in"] = about, a.stand_in
        keep.mkdir(parents=True, exist_ok=True)
        (keep / ("stand-in.json" if a.stand_in else "grade.json")).write_text(json.dumps(got, indent=1, default=str) + "\n", encoding="utf-8")
        if a.json:
            print(json.dumps(got, indent=1, default=str))
        if a.stand_in:
            print(FAKE)
            return 1
        if not a.json:
            for k, v in got["checks"].items():
                print(f"{'pass' if v['ok'] else 'FAIL'}  {k}: {v['detail']}")
            print(f"Run on {about['host']}, ttnn {about.get('ttnn')}. Logs and grade.json are in {keep}.")
        return 0 if all(v["ok"] for v in got["checks"].values()) and not a.only else 1
    except (cli.Refused, run.Failed, run.NoCard, LookupError, ValueError) as err:
        print(err, file=sys.stderr)
        return 2
    finally:
        place.close()


def again(folder, as_json) -> int:
    """Explains saved runs with the code as it is now: for work on the explanations between runs on a card."""
    want = {Path(c["file"]).stem: c for c in check.cases("tt")}
    rows = []
    for d in sorted(p.parent.parent for p in folder.glob("*/waits/run.json")):
        about = json.loads((d / "waits" / "run.json").read_text(encoding="utf-8"))
        case = want.get(Path(about["program"]).stem, {})
        log, notes = logs.load(d / "waits"), []
        for extra in ("noc", "sync"):
            if (d / extra / "profile_log_device.csv").exists():
                notes += logs.join(log, logs.load(d / extra), extra)
        rec = explain.record(log, case.get("function"), notes=notes, stand_in=about["stand_in"])
        rows.append({"program": about["program"], "want": case.get("cause"), "held_out": case.get("held_out"), "got": record.main_cause(rec), "unexplained": rec["unexplained"], "answer": rec["answer"]})
        if not as_json:
            r = rows[-1]
            print(f"{r['program']:<20} want {str(r['want']):<11} got {str(r['got']):<11} unexplained {r['unexplained']:.0%}  {r['answer']}")
    if as_json:
        print(json.dumps(rows, indent=1))
    print("Saved runs, explained again. This is not a grade." if rows else f"There are no saved runs in {folder}.", file=sys.stderr)
    return 0 if rows else 2


if __name__ == "__main__":
    raise SystemExit(main())
