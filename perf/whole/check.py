"""Runs the planted programs and compares the answer with what was planted: the main cause, the named part of it, and the line.

    python3 perf/whole/check.py               the ones for tuning
    python3 perf/whole/check.py --held-out    the others
    python3 perf/whole/check.py --only sum.c  one (repeatable)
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


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--held-out", action="store_true")
    ap.add_argument("--only", action="append")
    ap.add_argument("--json", metavar="FILE")
    a = ap.parse_args(argv)
    cases = [c for c in json.loads((PLANTED / "cases.json").read_text()) if (c["file"] in a.only if a.only else c["held_out"] == a.held_out)]
    rows = []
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
                    rec = explain.why(backends.Request(path=PLANTED / c["file"], command=command))
                    bad = record.problems(rec)
                    if bad:
                        raise ValueError("; ".join(bad))
                    row = judge(c, rec)
                    row["load"] = round(load, 1)
                    own = next(o for o in rec["overheads"] if o["name"] == "this profiler")
                    row["watched"] = row["wall"] + (own["seconds"] or 0)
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
    print(f"{'held out' if a.held_out else 'tuning'}: cause {sum(r['cause_ok'] for r in rows)} of {n}, named part {sum(r['part_ok'] for r in rows)} of {n}, line {sum(r['line_ok'] for r in rows)} of {n}")
    if a.json:
        Path(a.json).write_text(json.dumps(rows, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
