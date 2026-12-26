"""The work that job/capture.sh records: a small transformer-like training on every GPU, with faults put in on purpose. Needs PyTorch with CUDA. Started by torchrun.

    torchrun --nproc-per-node 4 job/capture_torch.py OUT --case healthy
"""
from __future__ import annotations

import argparse
import os
import time
from pathlib import Path

import torch
import torch.distributed as dist

CASES = {                                       # what each must show, written before any of it ran
    "healthy": "no rank is always late",
    "more_work": "rank 1 is always late, with more work: it runs half as many layers again",
    "same_kernels": "rank 1 is always late; its kernels are as many and each is larger, so 'slower, or more data' and not certain",
    "input": "rank 1 is always late, because of its input: it sleeps 30 ms a batch",
    "changes": "a different rank is late each step",
    "late_sender": "a ring of sends in which rank 0 begins 20 ms late: rank 1 waits for it",
    "links": "sends between every pair, 256 MB: the speed of each link against its limit",
    "exposed": "large all-reduces with nothing behind them",
    "hidden": "the same all-reduces behind computing: hidden behind computing for the most part",
    "groups": "all-reduces in two halves of the ranks, then in all (4 GPUs or more)",
}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("out")
    ap.add_argument("--case", choices=CASES, default="healthy")
    ap.add_argument("--steps", type=int, default=12)
    ap.add_argument("--no-profile", action="store_true", help="for a recorder outside, such as nsys")
    a = ap.parse_args()
    dist.init_process_group("nccl")
    rank, world, local = dist.get_rank(), dist.get_world_size(), int(os.environ["LOCAL_RANK"])
    torch.cuda.set_device(local)
    dev = torch.device("cuda", local)
    torch.manual_seed(0)
    n = 3072 + (1024 if a.case == "same_kernels" and rank == 1 else 0)
    x, w = torch.randn(n, n, device=dev), torch.randn(n, n, device=dev) / n
    grads = [torch.randn(16_000_000 if a.case not in ("exposed", "hidden") else 100_000_000, device=dev) for _ in range(4)]
    halves = [dist.new_group(range(world // 2)), dist.new_group(range(world // 2, world))] if a.case == "groups" and world >= 4 else None
    big = torch.zeros(64_000_000, device=dev) if a.case in ("links", "late_sender") else None
    Path(a.out).mkdir(parents=True, exist_ok=True)

    def layer():
        nonlocal x
        x = torch.nn.functional.gelu(x @ w) + x * 0.5

    def step(i):
        with torch.profiler.record_function("enumerate(DataLoader)#sleep"):
            time.sleep(0.030 if a.case == "input" and rank == 1 else 0.001)
        if a.case == "links":
            for s in range(world):
                for d in range(world):
                    if s != d and rank in (s, d):
                        dist.send(big, d) if rank == s else dist.recv(big, s)
            dist.barrier()
            return
        if a.case == "late_sender":
            if rank == 0:
                time.sleep(0.020)
            if rank % 2 == 0:
                dist.send(big, (rank + 1) % world)
                dist.recv(big, (rank - 1) % world)
            else:
                dist.recv(big, (rank - 1) % world)
                dist.send(big, (rank + 1) % world)
        more = a.case == "more_work" and rank == 1 or a.case == "changes" and rank == (i * 7 + 3) % world
        for g in grads:
            for _ in range(12 if more else 8):
                layer()
            if a.case == "hidden":
                h = dist.all_reduce(g, async_op=True)
                for _ in range(16):
                    layer()
                h.wait()
            elif halves:
                dist.all_reduce(g, group=halves[rank >= world // 2])
            else:
                dist.all_reduce(g)
        if halves:
            dist.all_reduce(grads[0])
        torch.cuda.synchronize()

    for i in range(4):
        step(i)
    torch.cuda.synchronize()
    dist.barrier()
    if a.no_profile:
        for i in range(a.steps):
            torch.cuda.nvtx.range_push(f"step {i}")
            step(i)
            torch.cuda.nvtx.range_pop()
    else:
        acts = [torch.profiler.ProfilerActivity.CPU, torch.profiler.ProfilerActivity.CUDA]
        with torch.profiler.profile(activities=acts, schedule=torch.profiler.schedule(wait=0, warmup=1, active=a.steps), on_trace_ready=lambda p: p.export_chrome_trace(f"{a.out}/rank{rank}.pt.trace.json.gz")) as p:
            for i in range(a.steps + 1):
                step(i)
                p.step()
    t = time.perf_counter()
    for i in range(a.steps):
        step(i)
    torch.cuda.synchronize()
    if rank == 0:                               # the same without a recorder, to see what recording costs
        Path(a.out, "unrecorded.log").write_text(f"{a.case} {world} GPUs: {(time.perf_counter() - t) / a.steps * 1e3:.3f} ms a step without the profiler\n")
    dist.destroy_process_group()


if __name__ == "__main__":
    main()
