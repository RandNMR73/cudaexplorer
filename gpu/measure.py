"""Measure one NVIDIA GPU, and write what came out into its chip file.

  python3 gpu/measure.py run -o l4.txt [--caches] [--gpu L4]   builds measure.cu, or caches.cu, and runs it on your Modal workspace; asks first, costs 2 to 5 cents
  python3 gpu/measure.py write l4.txt chips/l4.json [--caches]   replaces the facts and curves that program measured, and leaves all others as they are

The second one runs nothing and costs nothing.
"""
from __future__ import annotations

import argparse
import datetime
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
for p in (HERE.parent / "perf", HERE.parent / "perf" / "backends" / "cuda"):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

SOURCES = {"measure.cu": "gpu/measure.cu, run by `python3 gpu/measure.py run`", "caches.cu": "gpu/caches.cu, run by `python3 gpu/measure.py run --caches`"}
# where each measured thing belongs, and the unit it is easier to read in
UNITS = {"Load latency by size": "memory", "Shared memory load latency": "l1", "Atomic add latency, one lane alone": "l2", "Read bandwidth from device memory": "memory",
         "Read bandwidth from the L2 cache": "l2", "Multiply-adds, 32-bit float": "chip", "Copy": "link", "Empty launch": "chip", "Dependent": "sm",
         "First cache": "l1", "Second load after a miss, from L2": "l1", "Second load": "l2", "L2, latency": "l2", "Load of a line": "l1", "Load latency by span": "tlb1", "Constant load": "c0",
         "Time an instruction": "l1i", "Read bandwidth from the L1": "l1", "Read bandwidth from shared": "l1"}
NOTES = {"Dependent multiply": "From chains of 80 and 16, taken apart, so a few cycles of what surrounds them may remain: a count just above a whole number is probably that whole number.",
         "Dependent": "From chains of 80 and 16, taken apart. The compiler's own code for this step, which can be several instructions.",
         "Multiply-adds": "All SMs at once, wall time with the launch in it. It is below the documented peak. A clock lowered to stay within the card's power limit would explain that, but the clock can't be read there.",
         "Read bandwidth from device memory": "A 512 MB array read four times, so a part of it can come from L2.",
         "Read bandwidth from the L2 cache": "A 16 MB array read 400 times.",
         "Shared memory load": "Includes working out the address.",
         "First cache, latency by size": "One lane follows a ring in random order, a new 128-byte line each time.",
         "First cache, latency by places": "The same number of places stays however far apart they are, from 128 bytes to 1 MB. So the address doesn't decide where a line may go.",
         "First cache, places": "Found by halving, to one place. Two places in one 128-byte line share it: that is the line. Any more, and some loads miss.",
         "First cache, bytes": "For blocks of one lane. The driver sets shared memory aside for as many blocks as could live on the SM, not for one, so a larger block may leave more.",
         "Second load after a miss": "The clock's own reading is in each point: a hit shows as 90 here. 32 bytes further is a new miss, so a miss brings 32 bytes and not the line.",
         "Load of a line": "With the clock's own reading in it. A line only stored to is not in L1 but is in L2; a line loaded before the store is still in L1.",
         "L2, latency by places": "Places 32 or 64 bytes apart fill it as densely as 128, so its line is 128 bytes. 4,096 apart, some are lost from three quarters of its size on: there the address matters.",
         "Load latency by span": "Always the same 2 MB of lines, all in L2, spread over ever more memory. Past 32 MB a load takes about 10 cycles more, and nothing more happens up to 16 GB.",
         "Constant load": "The first 2 KB are quick. The next level holds all 64 KB a program can have, so where it ends isn't seen.",
         "Time an instruction": "Multiply-adds that each wait for the one before, which takes 4 cycles. So a cache whose misses are fetched ahead in that time, such as L0, doesn't show.",
         "Read bandwidth from the L1": "Every SM reads its own copy of the same 16 KB.",
         "Copy": "256 MB. It also depends on the computer the card sits in."}
SCALE = {"bytes/s": ("GB/s", 1e-9), "FLOP/s": ("TFLOP/s", 1e-12), "s": ("µs", 1e6)}
SAID = {"SMs": "sm", "L2 size": "l2", "Memory bus": "memory", "Memory size": "memory", "Highest clock": "chip", "Memory clock": "memory", "Shared memory a block can have": "l1"}


def measure(gpu="L4", program="measure.cu") -> str:
    import tempfile

    import cuda_studio
    uv, config = shutil.which("uv"), cuda_studio.installation()
    if not uv or not config:
        raise RuntimeError("Modal isn't set up. Run: uv run deploy.py")
    with tempfile.TemporaryDirectory() as d:
        reply = Path(d) / "reply.txt"
        env = {**os.environ, "MEASURE_GPU": gpu, "MEASURE_PROGRAM": program, "MEASURE_REPLY": str(reply), "MODAL_PROFILE": config.parent.parent.name}
        p = subprocess.run([uv, "run", "--quiet", "--no-project", "--python", "3.12", "--with", "modal==1.5.5", "modal", "run", "--env", config.parent.name, str(HERE / "measure_worker.py")],
                           env=env, capture_output=True, text=True)
        if not reply.is_file():
            raise RuntimeError("It could not be run on Modal: " + (p.stderr + p.stdout)[-1500:])
        return reply.read_text(encoding="utf-8")


def short(x):
    return float(f"{x:.4g}")


def facts(text, day, program="measure.cu"):
    """The facts and curves in one run's output."""
    rows = [r.split("\t") for r in text.splitlines() if r]
    on = next(r[3] for r in rows if r[:2] == ["D", "name"])
    same = {"source": SOURCES[program], "when": day, "on": on}
    out, curves = [], {}
    find = lambda table, name: next((v for k, v in table.items() if name.startswith(k)), "")  # noqa: E731
    for r in rows:
        if r[0] == "M":
            unit, by = SCALE.get(r[2], (r[2], 1))
            lo, mid, hi = (short(float(x) * by) for x in r[3:6])
            out.append({"unit": find(UNITS, r[1]), "name": r[1], "value": mid, "unit_of": unit, "kind": "measured", **same, "spread": [lo, hi], "note": f"The middle of {5 if program == 'caches.cu' else 9} runs. {find(NOTES, r[1])}".strip()})
        elif r[0] == "C":
            r = [r[0], r[1], None, *r[2:]] if program == "measure.cu" else r
            curves.setdefault((r[1], r[2], r[4]), []).append([int(r[3]), short(float(r[6]))])
        elif r[1] in SAID:
            out.append({"unit": SAID[r[1]], "name": f"{r[1]}, as the driver says", "value": float(r[3]) if "." in r[3] else int(r[3]), "unit_of": r[2] or None, "kind": "documented",
                        "source": "cudaGetDeviceProperties, asked by gpu/measure.cu", "when": day, "on": on})
    return out, [{"unit": find(UNITS, f"{name}, {series}"), "name": name, **({"series": series} if series else {}), "x": "places" if name.endswith("by places") else "bytes", "y": y, "points": points, "kind": "measured", **same,
                  "note": find(NOTES, name) or "One lane follows a ring in random order, a new 128-byte line each time. Each step includes working out the address."}
                 for (name, series, y), points in curves.items()]


def write(text, path, day, program="measure.cu"):
    doc = json.loads(path.read_text(encoding="utf-8"))
    new, curves = facts(text, day, program)
    ours = lambda f: f"gpu/{program}" in f["source"]  # noqa: E731
    doc["facts"] = [f for f in doc["facts"] if not ours(f)] + new
    doc["curves"] = [c for c in doc.get("curves", []) if not ours(c)] + curves
    path.write_text(json.dumps(doc, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")


def main(argv=None) -> int:
    a = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = a.add_subparsers(dest="what", required=True)
    r = sub.add_parser("run")
    r.add_argument("-o", dest="out", required=True)
    r.add_argument("--gpu", default="L4")
    r.add_argument("--caches", action="store_true")
    w = sub.add_parser("write")
    w.add_argument("text")
    w.add_argument("chip")
    w.add_argument("--caches", action="store_true")
    w.add_argument("--day", default=datetime.date.today().isoformat(), help="the day it was measured")
    a = a.parse_args(argv)
    program = "caches.cu" if a.caches else "measure.cu"
    if a.what == "write":
        write(Path(a.text).read_text(encoding="utf-8"), Path(a.chip), a.day, program)
        return 0
    from cli import ask_person
    if not ask_person({"title": f"Measuring an {a.gpu} on Modal", "cost": "about 2 to 5 cents on an L4, more on a larger card"}):
        print("That costs money, so a person has to agree at a terminal. Nothing was run.", file=sys.stderr)
        return 2
    Path(a.out).write_text(measure(a.gpu, program), encoding="utf-8")
    print(f"Saved to {a.out}.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
