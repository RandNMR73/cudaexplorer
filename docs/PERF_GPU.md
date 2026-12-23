# Why is this CUDA kernel slow?

The NVIDIA GPU backend of `python3 explorer.py why` (see [the record](../perf/FORMAT.md)). It is being built: **no result on a GPU has been
measured yet, so it has no grade.** To read a timeline another tool saved, which needs no GPU, see
[PERF_TRACE.md](PERF_TRACE.md).

## Nsight Compute doesn't start on Modal (found 2026-12-23)

An ordinary kernel runs and is timed on Modal's L4 (`poly`: 405 us a launch, 65 samples). Profiling it fails with `LibraryNotLoaded`. A loader trace names the
file: `libnvcuextend.so.620.70.10`, part of NVIDIA's 620 driver, which Modal's containers don't get. The driver itself allows profiling
(`RmProfilingAdminOnly: 0`). Until that file is there, no hardware counter or stall sample can be read, on any kernel.

## Ways to time stages inside a kernel

Compared from documentation and source, before any run here. The costs are to be measured.

| Way | Gives | Can't give |
| --- | --- | --- |
| `ktime` with `__mark__("name");` lines | each stage for each warp, with the waits and the instruction waited for; stamps stay in registers until the exit | every pass of a loop, by default; stages in a kernel nobody marked |
| `ktime` with `capture_mode: "probe"` | every pass of a loop, with its overhead measured beside the original kernel | the original binary: it is a recompiled build |
| Stall samples by source line | why a stage is slow, with no change to the kernel | when it ran |
| Counters sampled over time | how busy the card's memory and SMs were through the launch, with no change to the kernel | which stage, unless a timeline is laid beside it; anything shorter than about a microsecond |

So the plan is `ktime` for when, and stall samples grouped by the same marks for why.

**Clocks.** An SM's cycle counter can't be compared with another SM's, so `ktime` fits each one to the GPU-wide timer. That timer moves every 32 ns on
H100 and Blackwell but every 1,024 ns on A100 and L4 (from this repository's `ktime` help). On an L4, two events on different SMs less than about
a microsecond apart have no known order.
