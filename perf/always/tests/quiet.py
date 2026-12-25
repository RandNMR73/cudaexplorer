"""What only a quiet Mac can say about the recorder and the verdicts, from real times. python3 perf/always/tests/quiet.py cost|python|verdicts
It prints each pair as it comes, then what was found beside what was expected, and ends with 1 when one of them is missed. Expected, written on 2026-12-25 before the first run:
cost, python: a program that computes all the time takes less than 1% longer with the recorder in it, with the whole range that is 99% sure under 1.01. A range that reaches over 1.01 is `not shown`, not a pass.
verdicts: 20 pairs of the same program never say slower or faster, in 3 tries; 5% more work is `slower` in turns; 20 runs and 20 later ones of the same program aren't called slower or faster; 25% more work is `slower`
between different moments. A run the Mac spoiled may say `can't tell` with its reason: that is printed as spoiled and isn't a pass."""
import os
import random
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from always import changed, recorder, stats  # noqa: E402

SPLIT = ROOT / "always/planted/split.c"
LOOP = """
def work(n):
    out = 0
    for i in range(n):
        out += i %% 7
    return out
def main():
    for _ in range(%d):
        work(100000)
main()
"""


def say(*x):
    print(*x, flush=True)


def seconds(p):
    return p["facts"]["wall"] / 1e9


def cost(command, folder, pairs):
    order, alone, watched = random.Random(1), [], []
    recorder.once(command, folder, every=20)            # the first one builds and loads things
    for i in range(pairs):
        for light in order.sample((True, False), 2):
            (watched if light else alone).append(seconds(recorder.once(command, folder, light=light, every=20)))
        say(f"pair {i + 1}: {alone[-1]:.4f} s alone, {watched[-1]:.4f} s recorded, load {os.getloadavg()[0]:.1f}")
    r = stats.judge(alone, watched, paired=True, limit=0.01)["ratio"]
    if not r or not r["high"]:
        say(f"{pairs} pairs are too few to say")
        return False
    good = r["high"] < 1.01
    say(f"with the recorder it takes {r['value']:.4f} times as long, between {r['low']:.4f} and {r['high']:.4f}; expected under 1.01: {'shown' if good else 'not shown'}")
    return good


def verdicts(folder, n=20):
    order, good = random.Random(2), True

    def one(work, pair=None):
        p = recorder.once(["./split", str(work)], folder)
        p["facts"]["pair"] = pair
        return p

    def turns(work):
        a, b = [], []
        for i in range(n):
            for new in order.sample((True, False), 2):
                (b if new else a).append(one(work if new else 1000, i))
        return a, b

    def look(name, a, b, wanted):
        nonlocal good
        d = changed.compare(a, b)
        t = {"value": 0.0, "low": None, "high": None, **(d["time"]["ratio"] or {})}
        spoiled = d["conditions"] and d["verdict"] == stats.UNSURE
        right = d["verdict"] in wanted and not spoiled
        good &= right
        say(f"{name}: {d['verdict']}, {t['value']:.4f} times ({t['low'] or 0:.4f} to {t['high'] or 0:.4f}); wanted {' or '.join(wanted)}: {'spoiled' if spoiled else 'right' if right else 'WRONG'}. {d['why']}")
    for k in range(3):
        look(f"the same program in turns, try {k + 1}", *turns(1000), (stats.UNSURE,))
    look("5% more work in turns", *turns(1050), ("slower",))
    first, later, more = ([one(w) for _ in range(n)] for w in (1000, 1000, 1250))
    look("the same program at different moments", first, later, (stats.UNSURE,))
    look("25% more work at different moments", later, more, ("slower",))
    return good


def main(what, small=False):
    began = time.time()
    with tempfile.TemporaryDirectory() as tmp:
        os.environ["KERNEL_EXPLORER_HOME"] = f"{tmp}/home"      # nothing goes into the person's own history
        subprocess.run(["clang", "-O2", "-g", str(SPLIT), "-o", f"{tmp}/split"], check=True)
        (Path(tmp) / "loop.py").write_text(LOOP % 400)
        good = verdicts(tmp, 8 if small else 20) if what == "verdicts" else cost(["./split", "3000"] if what == "cost" else [sys.executable, "loop.py"], tmp, 3 if small else 40)
    say(f"{what}: {'as expected' if good else 'not as expected'}, {time.time() - began:.0f} s")
    return 0 if good else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1], "--small" in sys.argv))
