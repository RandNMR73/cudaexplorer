"""Runs the planted programs and compares the answer with what was planted: the main cause, the named part of it, and the line.

    python3 perf/whole/check.py               the ones for tuning
    python3 perf/whole/check.py --held-out    the others
    python3 perf/whole/check.py --only sum.c  one (repeatable)
    python3 perf/whole/check.py --cost        how much longer each one takes while it is watched: five pairs, in turn, without the kernel's recording
    --json FILE   also write every row, as it came out

It is not the grade of perf/check.py. The server is 127.0.0.1 and is started and stopped here, outside the watched program.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path[0] = str(HERE.parent)
import backends  # noqa: E402
import record  # noqa: E402
from whole import explain  # noqa: E402

PLANTED = HERE / "planted"


def make(file, out):
    """Build a planted program with line tables, as a person would for a profile. Needs nothing from the network."""
    src, exe = PLANTED / file, out / Path(file).stem
    env = dict(os.environ, GOTOOLCHAIN="local", GOFLAGS="-mod=mod", GOCACHE=str(out / "go"))
    how = {".c": ["/usr/bin/clang", "-O2", "-g", str(src), "-o", str(exe), *(["-lresolv"] if "resolv.h" in src.read_text() else [])],
           ".rs": ["rustc", "-O", "-g", str(src), "-o", str(exe)], ".go": ["go", "build", "-o", str(exe), str(src)]}.get(src.suffix)
    if how:
        subprocess.run(how, check=True, env=env, cwd=out, capture_output=True)
    return exe


def judge(case, rec) -> dict:
    causes = {c["id"]: c for c in rec["causes"]}
    main = record.main_cause(rec)
    row = {"file": case["file"], "held_out": case["held_out"], "want": case["cause"], "got": main, "cause_ok": main == case["cause"], "want_part": case["item"],
           "unexplained": rec["unexplained"], "answer": rec["answer"], "wall": rec["metric"]["value"], "shares": {k: round(v["share"], 3) for k, v in causes.items()}}
    parts = [p for p in causes.get(case["cause"], {}).get("parts", ())]
    top = parts[0] if parts else None
    row["part"] = top and top["name"]
    row["part_ok"] = bool(top) and (case["item"] is None or bool(re.search(case["item"], top["name"])))
    row["at"] = f"{Path(top['file']).name}:{top['line']}" if top and top["file"] else None
    row["line_ok"] = bool(top and top["file"]) and Path(top["file"]).name == Path(case["file"]).name and top["line"] in case["lines"]
    return row


def cost(command, tmp) -> dict:
    """Wall time with our library over the time without it, in pairs whose order alternates."""
    starter, library = explain.build()
    watched = dict(explain.watching(tmp / "cost"), PERF_WHOLE_ADD=str(library))
    ratios, plain = [], []
    for i in range(6):
        got = {}
        for add in (i % 2 == 0, i % 2 == 1):
            (tmp / "cost").mkdir(exist_ok=True)
            subprocess.run([str(starter), "plain", str(tmp / "counts"), *command], env=watched if add else None, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, check=True)
            c = explain.counted(tmp / "counts")
            got[add] = (c["end"] - c["start"]) * explain.R.TICK
            shutil.rmtree(tmp / "cost")
        if i:                               # the first pair warms up
            ratios.append(got[True] / got[False])
            plain.append(got[False])
    ratios.sort()
    return {"plain": sorted(plain)[2], "ratio": ratios[2], "low": ratios[0], "high": ratios[-1]}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--held-out", action="store_true")
    ap.add_argument("--only", action="append")
    ap.add_argument("--recorded", action="store_true", help="with the kernel's own recording")
    ap.add_argument("--cost", action="store_true")
    ap.add_argument("--json", metavar="FILE")
    a = ap.parse_args(argv)
    cases = [c for c in json.loads((PLANTED / "cases.json").read_text()) if (c["file"] in a.only if a.only else c["held_out"] == a.held_out)]
    rows = []
    backends.load("cpu")                        # it puts the folders on the path that a whole program's advice needs
    with tempfile.TemporaryDirectory(prefix="perf-planted-") as tmp:
        tmp = Path(tmp)
        server = subprocess.Popen([sys.executable, str(PLANTED / "server.py"), str(tmp / "ports")])
        try:
            while not (tmp / "ports").exists():
                time.sleep(0.05)
            ports = dict(zip(("{http}", "{slow}", "{dns}"), (tmp / "ports").read_text().split()))
            for c in cases:
                t0 = time.time()
                try:
                    words = {**ports, "{src}": str(PLANTED / c["file"])}
                    if "{exe}" in c["run"]:
                        words["{exe}"] = str(make(c["file"], tmp))
                    elif not shutil.which(c["run"][0]):
                        raise RuntimeError(f"{c['run'][0]} isn't installed")
                    command = tuple(words.get(x, x) for x in c["run"])
                    load = os.getloadavg()[0]
                    if a.cost:
                        row = {"file": c["file"], "load": round(load, 1), **cost(command, tmp)}
                        rows.append(row)
                        print(f"{row['file']:<20} {row['plain']:.3f} s alone, watched {row['ratio']:.3f} times as long ({row['low']:.3f} to {row['high']:.3f})  load {row['load']}", flush=True)
                        continue
                    rec = explain.why(backends.Request(path=PLANTED / c["file"], command=command, target=explain.RECORDED if a.recorded else None))
                    bad = record.problems(rec)
                    if bad:
                        raise ValueError("; ".join(bad))
                    row = judge(c, rec)
                    row["load"] = round(load, 1)
                    row["watched"] = max((s["end"] for s in rec["spans"]), default=None)
                except Exception as err:  # noqa: BLE001 - a failure is a miss, not a crash
                    row = {"file": c["file"], "held_out": c["held_out"], "want": c["cause"], "got": None, "error": f"{type(err).__name__}: {err}"[:400], "cause_ok": False, "part_ok": False,
                           "line_ok": False}
                row["took"] = round(time.time() - t0, 1)
                rows.append(row)
                yes = lambda x: "yes" if x else "NO "  # noqa: E731
                print(f"{row['file']:<20} cause {yes(row['cause_ok'])} part {yes(row['part_ok'])} line {yes(row['line_ok'])}  want {row['want']:<9} got {str(row['got']):<9} "
                      f"unexplained {row.get('unexplained', 0):>4.0%}  {row.get('part')} at {row.get('at')}  load {row.get('load')}  {row['took']} s {row.get('error', '')}", flush=True)
        finally:
            server.terminate()
            server.wait()
    n = len(rows)
    if not a.cost:
        print(f"{'held out' if a.held_out else 'tuning'}: cause {sum(r['cause_ok'] for r in rows)} of {n}, named part {sum(r['part_ok'] for r in rows)} of {n}, line {sum(r['line_ok'] for r in rows)} of {n}")
    if a.json:
        Path(a.json).write_text(json.dumps(rows, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
