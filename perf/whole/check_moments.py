"""Runs the planted programs for labels, slow moments and locks, and compares what was found with planted/moments/cases.json.

    python3 perf/whole/check_moments.py                 the ones for tuning
    python3 perf/whole/check_moments.py --held-out      the others
    python3 perf/whole/check_moments.py --only million.c
    python3 perf/whole/check_moments.py --cost          what one label and one lock cost, with and without the profiler, and how much longer whole programs take
    --json FILE   also write every row, as it came out

A slow call that only waited for a core is this Mac's doing, not a planted reason: it is counted apart and never as right. The number of slow calls is judged only when there were none of those.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import statistics
import subprocess
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path[0] = str(HERE.parent)
import backends  # noqa: E402
import record  # noqa: E402
from whole import check, explain  # noqa: E402

PLANTED = HERE / "planted/moments"
LABELS = HERE.parent / "labels"


def make(file, out) -> list:
    """The command that runs a planted program, built first when it needs to be."""
    src, exe = (PLANTED / file).resolve(), out / Path(file).stem
    how = {".c": ["/usr/bin/clang", "-O2", "-g", "-I", str(LABELS), str(src), "-o", str(exe)], ".cpp": ["/usr/bin/clang++", "-std=c++17", "-O2", "-g", "-I", str(LABELS), str(src), "-o", str(exe)],
           ".rs": ["rustc", "-O", "-g", str(src), "-o", str(exe)], ".swift": ["swiftc", "-O", "-g", str(src), "-o", str(exe)]}.get(src.suffix)
    if not how:
        return [sys.executable, str(src)]
    subprocess.run(how, check=True, cwd=out, capture_output=True)
    return [str(exe)]


def within(n, least_most) -> bool:
    return least_most[0] <= n <= least_most[1]


def judge(case, rec, size) -> dict:
    """{what was asked: (right, what was seen)}"""
    out, file = {}, Path(case["file"]).name
    labels = {l["name"]: l for l in rec.get("labels", [])}
    locks = rec.get("locks") or {"rows": [], "chains": [], "orders": []}
    here = lambda x, lines: bool(x and x.get("file")) and Path(x["file"]).name == file and (lines is None or x["line"] in ([lines] if isinstance(lines, int) else lines))  # noqa: E731
    for name, n in case["labels"].items():
        out[f"label {name}"] = (name in labels and labels[name]["count"] == n, labels.get(name, {}).get("count"))
    if not case["labels"]:
        out["no labels"] = (not labels, list(labels))
    if "steps" in case:
        got = [s for s in rec.get("steps", []) if s["name"] in case["labels"]]
        out["steps"] = (len(got) == case["steps"], len(got))
    want = case.get("slow")
    if want:
        slow = (labels.get(want["label"]) or {}).get("slow")
        groups = slow["groups"] if slow else []
        crowd = sum(g["count"] for g in groups if g["reason"] == record.NO_CORE)
        if want.get("few"):
            out["too few, and says so"] = (bool(slow) and slow["few"] and not groups, slow and slow["few"])
        else:
            out["slow calls"] = (None if crowd else bool(slow) and within(slow["count"], want["count"]), f"{slow['count'] if slow else 0}, {crowd} of them without a core")
        for r in want.get("reasons", []):
            mine = [g for g in groups if re.search(r["is"], g["reason"]) and (r["line"] is None or here(g, r["line"])) and ("by" not in r or here(g["by"], r["by"]))]
            n = len({c["start"] for g in mine for c in g["calls"]})              # one call can have two of the reasons a pattern allows
            out[f"reason {r['is']}"] = (within(n, r["count"]), n)
    want = case.get("lock")
    if want:
        top = next((r for r in locks["rows"] if r["waited"] and r["kind"] not in ("condition", "semaphore")), None)
        h = next((x for x in top["held_by"]), None) if top else None
        out["most waited for"] = (bool(top) and (want["name"] is None or want["name"] in top["name"]), top and top["name"])
        if want["by"]:
            out["held by"] = (here(h, want["by"]), h and f"{Path(h['file'] or '').name}:{h['line']}")
        if want["while"]:
            did = h["while"][0]["name"] if h and h["while"] else None
            out["meanwhile"] = (bool(did) and bool(re.search(want["while"], did)), did)
        if want["waiters"]:
            out["waiters"] = (bool(top) and any(here(w, want["waiters"]) for w in top["waiters"][:1]), top and [w["line"] for w in top["waiters"][:3]])
        if "busy" in want:
            out["busy"] = (bool(top) and (top["busy"] or 0) >= want["busy"], top and top["busy"])
    if "chain" in case:
        n = max((len({s["thread"] for s in c["steps"]}) for c in locks["chains"]), default=0)
        out["chain"] = (n == case["chain"], n)
    out["opposite orders"] = (len(locks["orders"]) == case["orders"], len(locks["orders"]))
    if "ring" in case and locks["orders"]:
        o = locks["orders"][0]
        lines = sorted({s["line"] for s in o["steps"]} | {s["held_since"]["line"] for s in o["steps"]})
        out["ring"] = (sorted(o["locks"]) == sorted(case["ring"]) and lines == case["ring_lines"], (o["locks"], lines))
    if "ring_size" in case and locks["orders"]:
        out["ring"] = (len(locks["orders"][0]["locks"]) == case["ring_size"], locks["orders"][0]["locks"])
    if "most_bytes" in case:
        out["size of the log"] = (size <= case["most_bytes"], size)
    if case.get("quiet"):
        out["nothing is claimed"] = (not locks["rows"] and not labels, len(locks["rows"]))
    return out


def log_size(command, tmp) -> int:
    """Bytes on the disk of what the recorder wrote. Its files are sparse, so their length says nothing."""
    logs = tmp / "size"
    logs.mkdir()
    subprocess.run(command, env=dict(os.environ, PERF_WHOLE_DIR=str(logs), DYLD_INSERT_LIBRARIES=str(explain.build()[1])), check=True, stdout=subprocess.DEVNULL)
    return sum(f.stat().st_blocks * 512 for f in logs.rglob("*") if f.is_file())


LOCK = r"""
#include <mach/mach_time.h>
#include <pthread.h>
#include <stdio.h>
static pthread_mutex_t m = PTHREAD_MUTEX_INITIALIZER;
int main(void) {
    mach_timebase_info_data_t b;
    mach_timebase_info(&b);
    uint64_t t0 = mach_absolute_time();
    for (int i = 0; i < 2000000; i++) { pthread_mutex_lock(&m); pthread_mutex_unlock(&m); }
    printf("%.3f ns each\\n", (double)(mach_absolute_time() - t0) * b.numer / b.denom / 2000000);
}
"""


def each_costs(tmp, title, programs) -> dict:
    """Nanoseconds a turn of a loop takes, for {what it is called: (program, the recorder's setting or None without it)}. Ten rounds in alternating order, after two to warm up."""
    _, library = explain.build()
    rows = {name: [] for name in programs}
    for i in range(12):
        for name in list(rows)[:: 1 if i % 2 else -1]:
            exe, moments = programs[name]
            env = dict(os.environ)
            if moments is not None:
                logs = Path(tempfile.mkdtemp(dir=tmp))
                env.update(PERF_WHOLE_DIR=str(logs), DYLD_INSERT_LIBRARIES=str(library), PERF_WHOLE_MOMENTS=moments)
            got = subprocess.run([str(exe)], env=env, capture_output=True, text=True, check=True).stdout
            if i > 1:
                rows[name].append(float(re.search(r"([\d.]+) ns each", got)[1]))
    base = statistics.median(next(iter(rows.values())))
    print(title)
    for name, v in rows.items():
        v.sort()
        print(f"    {name:<34} {statistics.median(v):7.2f} ns ({v[0]:.2f} to {v[-1]:.2f}), {statistics.median(v) - base:+.2f}", flush=True)
    return {k: {"median": statistics.median(v), "low": v[0], "high": v[-1]} for k, v in rows.items()}


def costs(tmp) -> dict:
    """One label (the planted million of them, against the same loop built without), one free lock taken and let go, and whole programs from start to end."""
    for name, src, more in (("with", PLANTED / "million.c", []), ("without", PLANTED / "million.c", ["-DPERF_LABELS_OFF"]), ("lock", tmp / "lock.c", [])):
        (tmp / "lock.c").write_text(LOCK)
        subprocess.run(["/usr/bin/clang", "-O2", *more, "-I", str(LABELS), str(src), "-o", str(tmp / name)], check=True)
    out = {"label": each_costs(tmp, "one label", {"no labels in the build": (tmp / "without", None), "labels, no profiler": (tmp / "with", None), "labels, watched": (tmp / "with", "1"), "labels, watched, labels off": (tmp / "with", "0")}),
           "lock": each_costs(tmp, "one free lock, taken and let go", {"no profiler": (tmp / "lock", None), "watched": (tmp / "lock", "1"), "watched, locks held not followed": (tmp / "lock", "0")}), "programs": {}}
    print("whole programs, watched against alone, five pairs")
    for file in ("million.c", "two_reasons.cpp", "one_lock.rs", "steps.py"):
        got = out["programs"][file] = check.cost(make(file, tmp), tmp)
        print(f"    {file:<18} {got['plain'] * 1e3:8.1f} ms alone, {got['ratio']:.3f} times as long watched ({got['low']:.3f} to {got['high']:.3f})", flush=True)
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--held-out", action="store_true")
    ap.add_argument("--only", action="append")
    ap.add_argument("--cost", action="store_true")
    ap.add_argument("--json", metavar="FILE")
    a = ap.parse_args(argv)
    cases = [c for c in json.loads((PLANTED / "cases.json").read_text()) if (c["file"] in a.only if a.only else c["held_out"] == a.held_out)]
    rows, right, judged = [], 0, 0
    with tempfile.TemporaryDirectory(prefix="perf-moments-") as tmp:
        tmp = Path(tmp)
        backends.load("cpu")                    # it puts the folders on the path that a whole program's advice needs
        if a.cost:
            print(f"load {os.getloadavg()[0]:.1f}")
            rows = costs(tmp)
            cases = []
        for c in cases:
            load, t0 = os.getloadavg()[0], time.time()
            try:
                rec = explain.why(backends.Request(path=PLANTED / c["file"], command=tuple(make(c["file"], tmp)), target=None, options={"once": True}))
                rec.pop("flame", None)
                bad = record.problems(rec)
                if bad:
                    raise ValueError("; ".join(bad))
                got = judge(c, rec, log_size(make(c["file"], tmp), tmp) if "most_bytes" in c else 0)
            except Exception as err:  # noqa: BLE001 - a failure is a miss, not a crash
                got = {"it ran": (False, f"{type(err).__name__}: {err}"[:400])}
            rows.append({"file": c["file"], "held_out": c["held_out"], "load": round(load, 1), "took": round(time.time() - t0, 1), "got": got})
            right += sum(ok is True for ok, _ in got.values())
            judged += sum(ok is not None for ok, _ in got.values())
            print(f"{c['file']:<24} load {load:.1f}, {rows[-1]['took']} s", flush=True)
            for what, (ok, saw) in got.items():
                print(f"    {'yes' if ok else 'can not tell' if ok is None else 'NO '}  {what}: {saw}", flush=True)
    if not a.cost:
        print(f"{'held out' if a.held_out else 'tuning'}: {right} of {judged} right")
    if a.json:
        Path(a.json).write_text(json.dumps(rows, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
