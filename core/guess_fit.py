"""What a wrong guess costs in the model's own terms, from the branch being worked out to the right instructions:  python3 core/guess_fit.py [CHIP]

Loops with a branch on random data (measure.py: guess_late, guess_chain) go through core/model.py with one guess in two wrong, for each cost in turn. The cost to use is the one that
comes nearest to the measured times of the loops with up to 8 adds before the branch. Longer ones are shown beside them: the model isn't right there at any cost.
"""
import copy
import random
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "core"), str(ROOT / "cpu")]
import arm64  # noqa: E402
import measure  # noqa: E402
import pipe  # noqa: E402

TURNS = 500


def loop(adds, chain):
    ops = ["ldrb\tw5, [x1, x8]", "add\tx8, x8, #1", "and\tx8, x8, x26", *["add\tw5, w5, #0"] * adds, *(["add\tx8, x8, x5", "sub\tx8, x8, x5"] if chain else []), "cbnz\tw5, LBB0_2"]
    return [arm64.decode(x) for x in ops]


def main(name="apple_m3"):
    model, chip, seen = pipe._module("model"), pipe.chip(name), measure.kept()[1]
    for core, costs in (("p", range(7, 16)), ("e", range(9, 18))):
        real = {(k, chain): next(p[1] for p in seen[f"{'guess_chain' if chain else 'guess_late'} {core.upper()}"]["points"] if p[0] == f"random, {k} adds") for chain in (False, True) for k in ((0, 8) if chain else (0, 2, 4, 8, 16, 32))}
        print(f"\n{core}: cycles a turn over the measured ones, by adds before the branch (c: each turn waits for the last)")
        print(f"{'cost':>5}{''.join(f'{str(k) + (chr(99) if c else str()):>7}' for k, c in real)}   typical, to 8 adds")
        for cost in costs:
            c = copy.deepcopy(chip)
            next(p for p in c["pipeline"] if p["id"] == core + "_guess")["latency"]["value"] = cost
            off = {}
            for (k, chain), r in real.items():
                prog, dice = pipe.program(loop(k, chain), TURNS, pipe.rules(c, core)), random.Random(7)
                prog[0].pop("place", None)
                prog[-1].pop("taken", None)
                prog[-1]["each"] = [{"taken": dice.random() < .5, "wrong_now": dice.random() < .5} for _ in range(TURNS)]
                off[k, chain] = model.run(c, core, prog, TURNS)["cycles"] - r
            short = [v for (k, _), v in off.items() if k <= 8]
            print(f"{cost:>5}{''.join(f'{v:>+7.1f}' for v in off.values())}   {(sum(v * v for v in short) / len(short)) ** .5:.2f}", flush=True)


if __name__ == "__main__":
    main(*sys.argv[1:])
