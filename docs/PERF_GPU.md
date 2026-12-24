# Why is this CUDA kernel slow?

The NVIDIA GPU backend of `python3 explorer.py why KERNEL.cu` (see [the record](../perf/FORMAT.md)). It takes an ordinary `.cu` file, works out a
launch, runs it on a card in your own Modal account and says where the time went, which line caused it and what to try.

**Proven on:** an NVIDIA L4 (sm_89), on Modal, 2026-12-23. Nothing here has been run on Blackwell, Hopper or any other card.

To read a timeline another tool saved, which needs no GPU, see [PERF_TRACE.md](PERF_TRACE.md).

## The grade

Single kernels, on an L4, 2026-12-23, printed by `perf/check.py`'s grade. Only the 10 held-out kernels count.

```
FAIL  right main cause: 7 of 10
FAIL  time explained: 8 of 10 at 95% or more
FAIL  first answer: slowest 199.05 s
FAIL  proof: 6 of 8 fixes won inside the predicted range
```

| Held-out miss | What happened |
| --- | --- |
| `curve`, `fahrenheit` | the timing tools refused the kernel's machine code, so only its time is known and the record says so |
| `halo` | said `compute`; the planted cause is `occupancy`. A wrong answer, with nothing in the record to warn of it |
| `rays` (proof) | the fix won by more than predicted: 0.173 of the time, where the range began at 0.183 |

Of the 8 tuning kernels, `poly` and `votes` were refused in the same way and the other 6 were right.

Whole programs, on an L4, 2026-12-23. 12 held-out programs, as printed:

```
FAIL  right main cause: 10 of 12
FAIL  time explained: 11 of 12 at 95% or more
FAIL  first answer: slowest 244.12 s
FAIL  proof: 5 of 12 fixes won inside the predicted range
```

| Held-out program | Language | Planted | Said | Unexplained | Fixed / slow time (predicted) |
| --- | --- | --- | --- | --- | --- |
| `swarm` | Warp | overhead | overhead | 0% | 0.088 (0.064 to 0.690) |
| `blur` | Numba | transfer | transfer | 1% | 0.221 (0.195 to 0.739) |
| `remote` | PyTorch | network | network | 0% | 0.293 (0.188 to 0.736) |
| `poll` | PyTorch | waiting | waiting | 0% | 0.284 (0.056 to 0.687) |
| `crowd` | PyTorch | sync | sync | 0% | 0.079 (0.005 to 0.667) |
| `chain` | CUDA C++ | occupancy | occupancy | 2% | 0.098 (0.099 to 0.703): won by slightly more than predicted |
| `waves` | CuPy | transfer | transfer | 5% | 0.174 (0.367 to 0.803): won by more than predicted |
| `beacon` | PyTorch | transfer | transfer | 2% | 0.196 (0.267 to 0.765): won by more than predicted |
| `shapes` | torch.compile | overhead | overhead | 0% | 0.940 (0.062 to 0.690): the planted fix hardly helps, so the label is weak |
| `sample` | JAX | overhead | overhead | 7% | 1.015 (0.157 to 0.725): the planted fix is no faster, so the label isn't confirmed |
| `mix` | Triton | transfer | **overhead** | 2% | 0.527 (0.541 to 0.867): right in the grade before this one. Its full answer wasn't kept, so why it changed isn't known |
| `keep` | PyTorch | storage | **overhead** | 1% | 0.801 (0.826 to 0.973): the disk was quick, so storage was not the largest part of a short run |

This is the fourth grade of whole programs, and the held-out set has changed on the way, so read it as less than a first look:

- **First run: 3 of 7 right**, 4 of 7 explained, 3 of 7 proven. CuPy and Numba had failed because the container lacked libraries, and `shapes` was stopped.
- **Second run: 5 of 7 right**, 6 of 7 explained, 2 of 7 proven, after the libraries were added.
- Then the time began to count from the program's start, imports and compiling included. Six of the seven older programs were made longer (4 to 60 times the steps) so that starting
  up wouldn't outweigh the planted fault, before any of them ran under the new account. `shapes` had been cut from 32 lengths to 8 after its first run was stopped. `remote`, `keep`, `poll` and `beacon` were written then.
- **Third run: 9 of 11 right**, 9 of 11 explained, 7 of 11 proven. `shapes` got no answer: PyTorch's own compiler helpers sometimes never end in Modal's sandbox (2 of 4 plain runs, with nothing
  of this tool loaded), so they were switched off afterwards.
- Then the operating system's and Python's own time was given names, and `crowd` was written for it. Its answer was seen once, by itself, before this grade.
- **The fourth run was begun twice.** The first time `chain` hung while it was recorded, and that was this tool's fault: its watch on `mmap` looked a function up inside the compiler's own
  allocator. It was fixed, and the grade above is the complete run after the fix.

| Line in [FORMAT.md](../perf/FORMAT.md) | State |
| --- | --- |
| Right main cause | not proven: 7 of 10 kernels, 10 of 12 programs. No false alarm, but one healthy kernel got no answer |
| Time explained | not proven: 8 of 10 kernels, 11 of 12 programs |
| Unmodified code | proven on the L4, for the kernels the timing tools accept |
| First answer under 10 seconds | not possible here: a rented card, a build and three captures took 20 to 199 seconds for a kernel, and 54 to 244 for a program |
| Proof | not proven: 6 of 8 kernels, 5 of 12 programs |
| Agents | the shared command line and MCP both read this backend; an answer through MCP was not tried on a card |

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

## Whole programs, in any language

`python3 explorer.py why --on cuda --run python train.py` runs a whole program in a container of its own in your Modal workspace. CUDA loads a small
library into it ([cuda_watch.cpp](../perf/backends/cuda/cuda_watch.cpp)), whatever language started it. That library records every kernel, copy and CUDA call,
and the line each launch came from: the innermost Python line that isn't in an installed package, or the C++ line from the debug tables (`-g`).

A second library ([cuda_calls.cpp](../perf/backends/cuda/cuda_calls.cpp)) notes every call that kept a thread waiting for 20 microseconds or more, in the program and
in every process it starts. The answer covers the whole run, from start to end. Each moment is one of these:

| The GPU | The thread that feeds it | Cause |
| --- | --- | --- |
| runs a kernel | anything | `unexplained`: why a kernel is slow inside isn't known here. A kernel with fewer blocks than the card has SMs is `occupancy` |
| only copies | anything | `transfer` |
| idle | inside a CUDA call | `launch` |
| idle | waits for a socket or a name | `network` |
| idle | reads, writes or forces a file to disk | `storage` |
| idle | sleeps, or waits for another process that gives no reason | `waiting` |
| idle | waits for another thread that gives no reason, or for Python's interpreter lock | `sync` |
| idle | has the operating system map, free or pin memory, or start a process, up to the moment the new process runs its first code | `system` |
| idle | none of these | `overhead`: it was running code, such as imports, a compiler or a Python loop |

- **A wait is followed to its end.** A program that waits for a data loader whose worker waits for a server is `network`; if the worker was computing it is `overhead`.
  A call still waiting when the program went on can't be what it waited for, so it isn't blamed. Which of several threads really woke another is worked out from times, not seen.
- **Python's own work has names.** Waiting for the interpreter lock and each garbage collection are rows in the table. A collection is the program's own work, so its time is `overhead`.
- Calls shorter than 20 microseconds are added up by name. The table shows a name when its calls took 0.1% of the run or more. Which of them held the program up isn't known, so
  they take no share.
- A slow call behind useful work goes in the `operations` table with its time, and takes no share.
- For the network, finding the name, connecting, sending and waiting for the answer are separate rows. The trip and the other machine's work can't be told apart.
- The program runs five times: once to warm up, three times with nothing loaded into it, which give the time, and once recorded, which gives the shares. A run longer than
  300 seconds is stopped.
- Only the files the command, its scripts and its imports name are sent, and the record lists them. Data files the program opens by itself aren't found.

Not seen, because Modal's sandbox (gVisor) counts none of them: page faults, context switches, waiting for a free core, moves between cores, interrupts, swapping, clock and heat limits.
This was checked on 2026-12-23 by touching 102,400 new pages, sleeping 200 times and crowding the cores: every counter stayed at 0, and `perf_event_open` isn't there. They
count as `overhead`, and every record says so.

Not named yet: allocation that needs no new memory from the system, loading libraries, locks taken with `pthread_mutex_lock`, files read through `mmap`, `io_uring`, programs that make system calls without the C library (Go, static binaries), and lines of waits in C++.
NCCL is **untested**: its kernels are counted as `transfer`, but that needs two GPUs, and one L4 can't show it. Network between machines is untested too; the planted
servers run in the same container and answer after a set 50 ms.

NVIDIA's stall sampling (CUPTI) was tried on Modal: it lists its 38 stall reasons and then refuses to start, and the same missing driver file is the only library that
doesn't load.

| Language | State | |
| --- | --- | --- |
| CUDA C++, PyTorch, CuPy, Numba, Warp, Triton | proven on the L4 | the cause was right and the fix won |
| torch.compile, JAX | untested | they run and the cause was named, but the planted fixes saved little or nothing |
| Julia, Rust, Fortran and others that use CUDA | untested | the recorder doesn't depend on the language, but the container has only the ones above |
| Several GPUs (NCCL) | untested | needs two cards |

Every torch program here runs with `TORCHINDUCTOR_COMPILE_THREADS=1`, for the reason under the grade.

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

## Look inside one launch

One paid run is saved to a file, and seven free views read it. Each takes `--json`. `python3 explorer.py launch` shows them on a page and as text, with the source of every
number: see [LAUNCH.md](LAUNCH.md). The commands below are the same views without that.

| Command | What it shows |
| --- | --- |
| `python3 gpu/look.py take KERNEL.cu -o look.json` | Runs the kernel on an L4. Asks first; 2 to 4 cents. `--sm N` picks the SMs to look at closely, otherwise the last to finish and a usual one |
| `python3 gpu/look.py warps look.json` | Warps alive on every SM over time, and each warp of the SMs looked at closely: start, end, and each timed wait with the instruction it waited for |
| `python3 gpu/look.py lanes look.json` | How many of the 32 lanes were on, for each instruction, and which lines lose the most |
| `python3 gpu/look.py memory look.json` | For each load, store and atomic: the step between lanes and from one time to the next, sectors and lines touched against the fewest that would do, and lines that warps share |
| `python3 gpu/look.py caches look.json` | Modelled: which loads and stores L1, L2 or device memory would answer, by line, and why the rest missed |
| `python3 gpu/look.py registers look.json` | Registers used against the warps that fit an SM |
| `python3 gpu/look.py units look.json` | For each SASS instruction: the unit that runs it, for how many cycles it is taken, the stall count and yield the compiler wrote, and which instruction's result it waits for |
| `python3 gpu/look.py slots look.json` | Modelled: every cycle of an SM's four schedulers, used or lost to one named cause. `--warps N`, and `--answered l1`, `l2` or `memory` for where loads are answered |

- Times are measured. The SMs' clocks agree to about a microsecond on an L4, so smaller differences between SMs mean nothing. In a loop only the last pass's waits are kept.
- Lanes and addresses come from up to 16 warps of one block in the middle, and from the first 511 records of each, or 1,023 in recordings made after 2026-12-24.
- How many warps fit is modelled from the size of the register file. It was compared with two SMs in each of three captures: with 8, 10 and 148 registers, 48, 48 and 8 warps were alive at
  once, and the model says 48, 48 and 8.
- Cache hits can't be measured on Modal, because that needs hardware counters. `caches` gives the traced addresses to the simulator all chips share (`cache/model.py`), with the
  sizes measured on the L4. It was compared with timed loads: the same while the data fits L1. Just past that the model misses everything, where the card misses about a third,
  because the card doesn't drop the line unused longest. Only the traced warps run in it, on empty caches.
- `units` reads the scheduling out of the machine code. For instructions not timed on an L4, the unit comes from a Blackwell card, and is marked `?`.
- `slots` plays the traced warps, or the listing once if none was traced. It was compared with a timed launch once, on 2026-12-24, for `gpu/slots_check.cu`: 131,072 warps of 643
  instructions in 211 us at 2,040 MHz use 84% of the L4's slots. For 48 such warps the model says 87%, 87% and 83% with loads answered by L1, L2 and device memory. That kernel is busy
  most of the time and hardly loads, so it is an easy case. **What the model blames lost slots on has never been checked.**
- A trace has no record of branches, barriers and exits, because they write no register. `slots` puts them back from the listing. Before 2026-12-24 it left them out, so barriers
  never showed in a traced launch.
  It names what it leaves out: misses of the instruction caches, register bank conflicts, the queue to memory, and any unit nobody has timed.
- `take` saves the scheduling, read from the studio's text of the machine code. That text was checked on an L4 on 2026-12-24. Files saved before that have none, and `units` then
  shows the units alone. `take` now asks for traces twice as long and times a plain launch too; the longer traces have not been run on a card.
- A kernel the timing tools refuse has only the registers view, and the file keeps the tool's reason.

## Facts about the L4

[chips/l4.json](../chips/l4.json) holds the parts of the card, how many there are, and what is known about each, with its source and whether it is measured, documented,
modelled or unknown. The measured part comes from [gpu/measure.cu](../gpu/measure.cu), run once on 2026-12-23, 9 times each:

| | Middle | Lowest to highest |
| --- | --- | --- |
| Load that hits L1, with its address worked out | 41.0 cycles | 41.0 to 41.0 |
| Load that hits L2 | 269.6 cycles | 269.5 to 269.7 |
| Load from device memory, 64 to 512 MB | 633 to 655 cycles | 632 to 655 |
| Read bandwidth, device memory | 306 GB/s | 303 to 311 |
| Read bandwidth, L2 | 2,209 GB/s | 2,142 to 2,241 |
| 32-bit float multiply-adds | 25.5 TFLOP/s | 25.4 to 25.7; NVIDIA's peak is 30.3 |

`python3 gpu/measure.py run -o l4.txt` measures again, asks first and costs 2 to 5 cents. `python3 gpu/measure.py write l4.txt chips/l4.json` puts the result in the file.

### Its caches

The `memory` part of the same file describes each level. These were measured by [gpu/caches.cu](../gpu/caches.cu) with one lane that follows a ring, on 2026-12-23:

| | |
| --- | --- |
| L1, no shared memory | 712 lines of 128 bytes stay, 89 KB, whether they are 128 bytes or 1 MB apart. So an address doesn't decide where its line goes |
| L1, with shared memory | 57 KB stay with 1 KB a block, 21 KB with 4 KB or more. This was with blocks of one lane, where the driver sets aside for many blocks |
| What a miss brings | 32 bytes, from L2 and from device memory |
| Stores | go through to L2. They don't bring a line into L1, and one that was there stays usable |
| L2 | 48 MB in lines of 128 bytes. Places 4,096 bytes apart start to miss at three quarters of that |
| TLB | loads spread over more than 32 MB take about 10 cycles longer. Nothing more is added up to 16 GB |
| Constants | 34 cycles up to 2 KB, then 121 up to all 64 KB |
| Instructions | loops up to 96 KB run at full speed, 192 KB doesn't. The L0 cache didn't show |

L2 has 24 slices, as the driver says. Not known: its ways, whether it keeps what L1 holds, and which line either drops. The latency of L2 came out between 270 and 284 cycles on three runs.
`python3 gpu/measure.py run -o caches.txt --caches` measures them again for 1 to 3 cents, after asking.

### Inside an SM

The `pipeline` and `work` parts of the same file follow an instruction from the instruction caches to the end of its warp, 27 parts in all. Nothing was run for them: the values are
NVIDIA's documents, and timings on an L4 that come with this repository, made by CUDA Explorer's authors (`measured/data/isa/sm_89`, `sass-isa/timing/law.json`).

| | |
| --- | --- |
| Four schedulers an SM | each starts one instruction a cycle, never two. A count of 1 with the yield costs the warp 2 cycles |
| Float multiply-add | one a cycle for each scheduler, from two sets of 16 cores. The result is there after 4 cycles, or 5 for an integer instruction |
| Integer and logic; whole-number multiply | one every 2 cycles |
| Reciprocal, root, conversion | one every 8 cycles |
| 64-bit multiply-add | one every 16 cycles, taken to be one unit for all four schedulers |
| Loads, shared memory, indexed constants | one every 2 cycles for the whole SM |
| Register banks | 2, even and odd. A third register from one bank costs a cycle, unless it was kept from the instruction before |

Not known, and marked so with the reason: the size of the L0 instruction cache and of the instruction buffers, how many instructions are fetched at once, the depth of the queue to memory,
how the scheduler picks among ready warps, and the rates of the branch, uniform, texture and tensor units on this card.

## Every form a kernel takes

`python3 gpu/forms.py` writes the documents that [lower/FORMAT.md](../lower/FORMAT.md) describes. It is free and starts nothing on Modal.

| From | Gives |
| --- | --- |
| a `.cu` file | Clang's route on this computer: preprocessed source, syntax tree, LLVM IR before and after its passes, machine IR, PTX, and the text before and after every pass that changed something. A different compiler from nvcc, so marked `rebuilt` |
| a folder made with `nvcc --keep` | nvcc's own files: preprocessed source, the front end's output for device and host, PTX, and SASS if `nvdisasm -c -g` wrote it |
| a Triton cache or bundle | Triton IR, Triton GPU IR, LLVM IR and PTX |

Not available: the NVVM IR inside nvcc, which has no documented option to write it, and anything ptxas does between PTX and SASS, which NVIDIA doesn't publish.

## Stages inside a megakernel

The saved answer keeps the stages over time, so `python3 explorer.py timeline last` draws them ([TIMELINE.md](TIMELINE.md)). That path is tested on made-up replies; no card has run since it was added.
When a launch of the same kernel has been recorded, the answer and its timeline both link to it ([LAUNCH.md](LAUNCH.md)).

Put `__mark__("name");` before each stage. The record then has a `stages` table: each stage's share of the time, what it waited for, and what the whole launch would save if
that stage took no time. Run on the L4, 2026-12-23:

| | Largest stage right | Main cause right |
| --- | --- | --- |
| Tuning (`kiln`, `anchor`, `toll`) | 3 of 3 | 1 of 2 (`kiln` has only a stage planted) |
| Held out (`press`, `relay`, `choir`) | 2 of 3 | 0 of 3 |

`relay` named `handover` where the planted stage was `run`. No cause is given for the others, because the tools that explain the waits refuse those kernels. The fixed
versions were never compared by A/B, so what a stage would save is **not proven**.

| Way | Gives | Can't give |
| --- | --- | --- |
| `ktime`, `capture_mode: "probe"` (used) | every pass of every stage for one warp in each block, also for kernels the usual capture refuses. It took 1.00 to 1.04 times as long, and 2.38 times for `toll`, which has marks close together | the original binary: it is a recompiled build |
| `ktime`, usual capture | each stage for each warp | every pass of a loop on an L4: it keeps the last, so it isn't used |
| Stall samples and counters over time | why a stage is slow, with no change to the kernel | anything on Modal today, for the reason above |

An SM's cycle counter can't be compared with another SM's, so `ktime` fits each one to the GPU-wide timer. That timer moves every 32 ns on H100 and Blackwell but
every 1,024 ns on A100 and L4. On an L4, two events on different SMs less than about a microsecond apart have no known order. When the clocks can't be lined up, as for
`toll`, the shares are still given and the savings are left out.
