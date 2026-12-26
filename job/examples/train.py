"""A small real job in plain Python: several processes fit one line to data, each on its own share, and average what they learned after every batch. To try the job view on.

    python3 job/examples/train.py logs --ranks 4 [--steps 40] [--slow-input RANK]
    python3 explorer.py job logs"""
from __future__ import annotations

import argparse
import array
import multiprocessing
import random
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import mark  # noqa: E402

BATCH, NUMBERS = 6000, 20_000


def average(rank, pipes, values):
    """An all-reduce through rank 0: everyone sends, it adds up, everyone gets the sum."""
    if rank:
        pipes[0].send_bytes(values.tobytes())
        got = array.array("d")
        got.frombytes(pipes[0].recv_bytes())
        return got
    total = values
    for p in pipes:
        other = array.array("d")
        other.frombytes(p.recv_bytes())
        total = array.array("d", map(float.__add__, total, other))
    for p in pipes:
        p.send_bytes(total.tobytes())
    return total


def batches(rank, steps, slow):
    r = random.Random(rank)
    for _ in range(steps):
        if rank == slow:
            time.sleep(0.025)                           # a disk that answers late
        xs = [r.random() for _ in range(BATCH)]
        yield xs, [3 * x + 1 + r.gauss(0, 0.1) for x in xs]


def work(rank, world, pipes, folder, steps, slow):
    job = mark.start(folder, rank=rank, world=world, local_rank=rank, name="train.py")
    a = b = 0.0
    for xs, ys in job.steps(batches(rank, steps, slow), items=lambda batch: len(batch[0])):
        for _ in range(4):
            da = sum((a * x + b - y) * x for x, y in zip(xs, ys)) / BATCH
            db = sum(a * x + b - y for x, y in zip(xs, ys)) / BATCH
            a, b = a - 0.3 * da, b - 0.3 * db
        values = array.array("d", [a, b]) + array.array("d", bytes(8 * NUMBERS))
        with job.exchange("all_reduce", bytes=len(values) * 8):
            values = average(rank, pipes, values)
        a, b = values[0] / world, values[1] / world
    job.end()
    if not rank:
        print(f"{world} processes, {steps} steps: y = {a:.2f} x + {b:.2f}")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("folder")
    ap.add_argument("--ranks", type=int, default=4)
    ap.add_argument("--steps", type=int, default=40)
    ap.add_argument("--slow-input", type=int, default=-1)
    a = ap.parse_args()
    ctx = multiprocessing.get_context("spawn")
    ends = [ctx.Pipe() for _ in range(a.ranks - 1)]
    all_ = [ctx.Process(target=work, args=(r, a.ranks, [e[0] for e in ends] if r == 0 else [ends[r - 1][1]], a.folder, a.steps, a.slow_input)) for r in range(a.ranks)]
    for p in all_:
        p.start()
    for p in all_:
        p.join()
    return max(abs(p.exitcode or 0) for p in all_)


if __name__ == "__main__":
    raise SystemExit(main())
