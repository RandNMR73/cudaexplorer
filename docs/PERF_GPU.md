# Why is this CUDA kernel slow?

The NVIDIA GPU backend of `python3 explorer.py why` (see [the record](../perf/FORMAT.md)). It is being built: **no result on a GPU has been
measured yet, so it has no grade.** What works today, free and with no GPU, is reading a timeline that another tool saved.

## A saved timeline from inside one launch

    python3 perf/backends/cuda/cuda_traces.py FILE [--json]

| File | From | What it can say |
| --- | --- | --- |
| `.txt` | [Helion](https://github.com/pytorch/helion)'s megakernel timeline | time and waits in each stage, idle and late SMs, which stage would shorten the launch |
| `.json` | [Intra-Kernel Profiler](https://github.com/yao-jz/intra-kernel-profiler) | the same when the trace holds every block; time in each stage when it holds some of them |
| `.mkprof` 1.2 | the `throughput` branch of [Megakernels](https://github.com/HazyResearch/Megakernels) | time and waits in each stage |

- **Working time stays unexplained.** A timeline says when a stage ran, not what limited it.
- **`if halved`** replays the launch with one stage taking half as long. The files don't say who released a wait, so it is worked out twice: from
  the last worker to finish before it, and from everyone who had finished. The range is those two answers. It is modelled, not measured.
- **`.mkprof` can't compare SMs.** Each thread's times count from its own start, which the file doesn't keep.
- **`.mkprof` waits.** The exporter's default table calls event 5 a wait, but the kernels write 7. The reader uses 7 for files with that table.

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
