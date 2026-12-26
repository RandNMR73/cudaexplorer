"""The core model on loops whose branches go both ways, against this Mac:

    python3 core/tests/branchy/run.py predict       model every case with its recorded branches, into predicted.json. Times nothing
    python3 core/tests/branchy/run.py measure       time every case that has no time yet, into measured.json
    python3 core/tests/branchy/run.py show          one beside the other

predicted.json was committed before anything was timed, and isn't written again when the model changes: `predict --to FILE` puts new ones elsewhere.
predicted_2.json is the model with one more rule, for branches that change their way. The rule comes from `core/measure.py show turning` and not from these loops, but the times of the
first 16 were known by then. The four of fresh.c weren't timed yet.
"""
import json
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[2] / "cpu"))
import core  # noqa: E402
import deep  # noqa: E402
import pipe  # noqa: E402

LOOPS = {"above": 1, "rare": 1, "ladder": 1, "pack": 1, "bits": 2, "gcds": 2, "words": 1, "steps": 1}           # which loop of the function: the outer one, where there are two
SIZES = (4096, 200_000)                 # outcomes that fit into the predictor's memory, and that don't


FRESH = {"clip": 1, "zeros": 1, "every": 1, "digits": 2}         # written after the first 16 were timed


def cases():
    for name, loop in {**LOOPS, **FRESH}.items():
        text = (HERE / ("fresh.c" if name in FRESH else "loops.c")).read_text()
        for n in SIZES:
            yield f"{name} {n}", {"source": text.replace("n = 4096", f"n = {n}"), "function": name, "compiler": "clang", "target": "arm-native", "flags": "-O3", "lang": "c"}, loop


def main(args):
    what = args[0] if args else "show"
    to = Path(args[args.index("--to") + 1]) if "--to" in args else HERE / {"predict": "predicted.json", "measure": "measured.json"}.get(what, "")
    if what == "show":
        p, m = (json.loads((HERE / f).read_text()) if (HERE / f).exists() else {} for f in (args[1] if len(args) > 1 else "predicted.json", "measured.json"))
        print(f"{'':<16}{'branches stay':>18}{'modelled':>10}{'measured':>10}{'off':>7}   wrong guesses a turn, modelled")
        for k, x in p.items():
            t = m.get(k)
            print(f"{k:<16}{x['straight']:>18.2f}{x['cycles']:>10.2f}" + (f"{t['cycles']:>10.2f}{x['cycles'] / t['cycles'] - 1:>+7.0%}" if t else f"{'':>17}") + f"   {x['wrong']:.3f}")
        return 0
    have, end = json.loads(to.read_text()) if to.exists() else {}, time.time() + 50
    for k, call, loop in cases():
        if k in have:
            continue
        if time.time() > end:
            print("more is left")
            return 0
        if what == "predict":
            built = deep.listing(**call)
            x = deep.loops_of(built)[loop - 1]
            g = pipe.look(built, x["start"], x["end"], "apple_m3", args=call, real=True)
            have[k] = {"cycles": g["cycles"], "straight": straight(built, x), "wrong": g["path"]["wrong"], "turns": g["path"]["of"], "cut": g["path"]["cut"], "instructions": g["instructions"], "text": g["doubts"][-1]}
        else:
            run, turns = core.run(**call), int(k.split()[1])      # each of these loops makes one turn an element
            have[k] = {"cycles": round(run["cycles"] / turns, 3), "spread": run["spread"], "notes": run["notes"], "when": time.strftime("%Y-%m-%d"), "on": core.machine()["cpu"]}
        to.write_text(json.dumps(have, indent=1) + "\n")
        print(k, have[k]["cycles"], flush=True)
    return 0


def straight(built, x):
    """The same with no branch inside jumping, as the model did before."""
    return pipe.look(built, x["start"], x["end"], "apple_m3")["cycles"]


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
