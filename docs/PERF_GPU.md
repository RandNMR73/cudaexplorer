# Why is this CUDA kernel slow?

The NVIDIA GPU backend of `python3 explorer.py why KERNEL.cu` (see [the record](../perf/FORMAT.md)). It takes an ordinary `.cu` file, works out a
launch, runs it on a card in your own Modal account and says where the time went, which line caused it and what to try.

**Proven on:** an NVIDIA L4 (sm_89), on Modal, 2026-12-23. Nothing here has been run on Blackwell, Hopper or any other card.

To read a timeline another tool saved, which needs no GPU, see [PERF_TRACE.md](PERF_TRACE.md).

## The grade

GRADE_GOES_HERE

## Where the numbers come from

| Number | From | Kind |
| --- | --- | --- |
| Time a launch | a plain run of the unchanged kernel, dozens of samples | measured |
| How long each warp waited, and for which instruction | `ktime`, on a copy of the kernel with timestamps in it | measured |
| When each SM had its last warp | the same timed run | measured |
| Instructions run, lanes switched on, addresses touched | `sass_trace` of one warp in the middle of the launch | measured on that warp, then scaled to all |
| Share of time the schedulers were issuing | instructions x warps / (4 schedulers x cycles) | worked out from the two above |
| How the idle time splits between causes | in proportion to the warps' own waits | **modelled** |
| The least time possible | the bytes the kernel asks to read at 300 GB/s, or its instructions at full issue rate, whichever is longer | modelled |

The timestamps slow a tight loop, up to 2.2 times on one planted kernel. So the time never comes from the timed copy, only the shares do, and the record says
how much slower the copy ran.

What no wait, turn at the scheduler or fixed latency covers is `unexplained`. It is not spread over the causes.

## What it can't see

**No hardware counters.** Nsight Compute doesn't start on Modal's GPUs. It fails with `LibraryNotLoaded`, and a loader trace names the file that isn't there:
`libnvcuextend.so.620.70.10`, part of NVIDIA's driver. The driver itself allows profiling (`RmProfilingAdminOnly: 0`). So there are no cache hit rates, no
measured memory use and no stall samples. Every record says so.

Two of NVIDIA's driver packages of that version were checked against their published checksums and listed: `libcuda1` (Debian 12) and `libnvidia-compute`
(Ubuntu 24.04). Neither holds the file. Which package does isn't known, so the GPU image is unchanged.

**Kernels the timing tools refuse.** `ktime` and `sass_trace` rewrite the machine code, and some kernels can't be rewritten:

- a long loop that the assembler leaves through `CALL.REL.NOINC`
- a kernel that ends in an atomic and leaves no register that is safe to use

Then only the plain time is known, the rest is `unexplained`, and the record gives the tool's own reason.

**One warp stands for all** when instructions are counted. A kernel whose warps do very different work gets a rough `compute` share.

## What it changes and makes up

Nothing in your file. An array of structs is passed to the studio's copy as floats and cast back in the first statement, because the studio launches only arrays of
numbers. Sizes and values nobody gave are made up, and the record lists each one.

## Planted programs

18 ordinary kernels in `perf/backends/cuda/planted`, 10 of them held out. Before the grade, the held-out ones were only checked for whether they build and whether
`ktime` accepts them; one launch rule was fixed because of that (random whole numbers wider than a byte). No result of theirs was looked at.

Three of the tuning programs were redesigned after A/B runs showed that their labels were wrong:

| Program | What the A/B run showed |
| --- | --- |
| `votes` | meant to be slow from atomics, but the compiler merged each warp's atomics into one and memory was the larger share |
| `scratch` | meant to have too few warps, but it issued on three quarters of its slots anyway |
| `choose` | useful work was as large as the waste; it now has four paths in place of two |

## Every form a kernel takes

`python3 gpu/forms.py` writes the documents that [lower/FORMAT.md](../lower/FORMAT.md) describes. It is free and starts nothing on Modal.

| From | Gives |
| --- | --- |
| a `.cu` file | Clang's route on this computer: preprocessed source, syntax tree, LLVM IR before and after its passes, machine IR, PTX, and the text before and after every pass that changed something. A different compiler from nvcc, so marked `rebuilt` |
| a folder made with `nvcc --keep` | nvcc's own files: preprocessed source, the front end's output for device and host, PTX, and SASS if `nvdisasm -c -g` wrote it |
| a Triton cache or bundle | Triton IR, Triton GPU IR, LLVM IR and PTX |

Not available: the NVVM IR inside nvcc, which has no documented option to write it, and anything ptxas does between PTX and SASS, which NVIDIA doesn't publish.

## Stages inside a megakernel

Not proven on a card. The planted megakernels in `planted/mega` have never been run. Compared from documentation and source:

| Way | Gives | Can't give |
| --- | --- | --- |
| `ktime` with `__mark__("name");` lines | each stage for each warp, with the waits and the instruction waited for | every pass of a loop on an L4, whose architecture has no ring or log mode |
| `ktime` with `capture_mode: "probe"` | every pass of a loop, with its cost measured beside the original | the original binary: it is a recompiled build |
| Stall samples and counters over time | why a stage is slow, with no change to the kernel | anything on Modal today, for the reason above |

An SM's cycle counter can't be compared with another SM's, so `ktime` fits each one to the GPU-wide timer. That timer moves every 32 ns on H100 and Blackwell but
every 1,024 ns on A100 and L4. On an L4, two events on different SMs less than about a microsecond apart have no known order.
