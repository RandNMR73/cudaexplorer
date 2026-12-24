"""Vortex's kernels: right results, a reason for every cycle, and whether the faster versions are faster. Seconds, once Vortex is set up.

    python3 perf/backends/rtl/tests/vortex.py
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
import backends  # noqa: E402
import record  # noqa: E402


def main():
    backends.load("rtl")
    from perf_backend_rtl import build, design, explain
    d = design.load("vortex")
    if not build.fetched(d):
        print("Skipped: Vortex isn't here. Get it with: python3 explorer.py rtl setup vortex")
        return 0
    cost, said, bad = {}, {}, 0
    for f in sorted((d.folder / "kernels").glob("*.cpp")):
        note = explain.run(f, target="vortex")
        r = explain.record_of(note)
        faults = record.problems(r) + ([note["wrong"]] if note["wrong"] else []) + ([] if note["done"] else ["it did not finish"])
        bad += bool(faults) or r["unexplained"] > 0.05
        cost[f.stem], said[f.stem] = note["cycles"], r["advice"]
        top = ", ".join(f"{c['id']} {c['share']:.0%}" for c in r["causes"][:3])
        print(f"{'ok ' if not faults else 'NO '} {f.name:<22} {note['cycles']:>7,} cycles  unexplained {r['unexplained']:.1%}  {top}  {'; '.join(faults)}")
    sys.path.insert(0, str(Path(__file__).resolve().parents[4] / "lower"))
    import lowering
    from perf_backend_rtl import forms
    doc = forms.program(d.folder / "kernels/column.cpp", "vortex")
    linked = {k["to"] for k in doc["links"]}
    faults = lowering.problems(doc) + [f"nothing in {f['id']} has a source line" for f in doc["forms"][1:] if f["id"] not in linked]
    bad += bool(faults)
    print(f"{'NO ' if faults else 'ok '} {len(doc['forms'])} forms of column.cpp, {sum(s['changed'] for s in doc['steps'])} of {len(doc['steps'])} passes changed it  {'; '.join(faults)}")
    for f in sorted(k for k in cost if k.endswith("_fixed")):
        slow = f.removesuffix("_fixed")
        bad += cost[f] >= cost[slow]
        ratio, first = cost[f] / cost[slow], said[slow][0]
        low, high = first["predicted"]["low"], first["predicted"]["high"]
        print(f"{'ok ' if ratio < 1 else 'NO '} {f}: {ratio:.2f} of {slow}'s cycles; the advice for {first['cause']} said {low:.2f} to {high:.2f}: {'inside' if low <= ratio <= high else 'OUTSIDE'}")
    return 1 if bad else 0


if __name__ == "__main__":
    raise SystemExit(main())
