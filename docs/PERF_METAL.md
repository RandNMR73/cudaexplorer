# The GPU of this Mac, through Metal

Says why a compute kernel, or a whole program that uses Metal, is slow on an Apple GPU. It needs an Apple chip and the full Xcode; no root, and your files aren't changed.

    python3 explorer.py why blur.metal:blur                          # one kernel, with made-up inputs
    python3 explorer.py why blur.metal --set n=65536 --threads 65536 # with yours
    python3 explorer.py why --on metal --run python3 train.py        # a program as it is, such as one that uses MLX
    python3 explorer.py lower blur.metal --list                      # every form Apple's tools turn it into

## What this Mac gives a program

Tried on an Apple M3 with macOS 15.8.1 and Xcode 16.1, on 24 December 2026.

| Asked | Answer | Documented by Apple |
| --- | --- | --- |
| Hardware counters (`MTLDevice.counterSets`) | one set, `timestamp`, with one counter, `GPUTimestamp`. No cache, stall or occupancy counter | yes |
| Where they can be read | at the edges of a compute pass. Not around a dispatch | yes |
| Time of a command buffer | `GPUStartTime`, `GPUEndTime` | yes |
| Pipeline properties | SIMD width 32, at most 1024 threads in a threadgroup (fewer when a kernel needs many registers), threadgroup memory | yes |
| The kernel as AIR, Apple's LLVM IR, with lines and every compiler pass | `metal -S -emit-llvm`, `-mllvm -print-changed` | the tool yes; AIR's own functions no |
| The kernel's machine code | bytes and the line of each piece, with `metal-tt`, `metal-objdump` and `dwarfdump` | the tools yes |
| The same as instructions | no: `metal-objdump` says "no instruction printer for target agx3" | - |
| Compiler statistics (registers, spills) | sections with such names exist and are empty | no |
| GPU energy, clock states, reasons for a lower clock | IOReport, without root | **no, private** |
| The clock of each state | the power manager's `voltage-states9` in the I/O registry | **no, private** |

`xctrace` has the instruments Metal System Trace and Metal GPU Counters. A recording of a small MLX program with the template Metal System Trace, made and
exported from the command line, held as data: when each encoder ran on the GPU, each command buffer's hand-over and end, the clock's states, and the names of the shaders. The tables for counter values
(`gpu-counter-value`, `metal-gpu-counter-intervals`) and for the shader profiler (`gpu-shader-profiler-sample`, `metal-shader-profiler-intervals`) are there and were **empty**. A second recording,
with the instrument Metal GPU Counters itself, had them empty too. Why wasn't looked into: other settings, made in Instruments' window, may fill them. So the profiler
doesn't use `xctrace`: what it exported, Metal gives a program directly.

## Where the numbers come from

With no counter to read, every cause is an experiment. The kernel's AIR is rewritten, and one thing is changed at a time.

| Number | How | Kind |
| --- | --- | --- |
| time of a dispatch | the GPU's own start and end, over many runs. Building the command buffer, handing it over, waiting for the start and waiting to be told are listed apart. Nothing is copied: the CPU and GPU share memory | measured |
| how often each line ran, and with how many of its 32 lanes | a copy of the kernel that counts itself | exact for the inputs used |
| `memory`, `l1_miss` | a copy in which each access goes through a mask that the host sets. The same instructions run with all accesses kept within 4 KB (the first cache), within 1 MB (the cache all cores share), and where they belong | measured |
| the same for one line | only that line's access is kept near | measured |
| `sync` | copies in which atomic operations are plain ones, or barriers are left out | measured |
| `divergence` | when lanes are idle, a copy in which the 32 threads of a SIMD group go the way of one of them, a different one from group to group | measured |
| `imbalance`, `occupancy` | 4 copies at once, or 16 or 64 when four cost hardly more than one. If they take less than that many times as long, part of the GPU was free. The counts per threadgroup say whether the work was uneven | measured |
| `launch` | an empty kernel of the same shape | measured |
| `compute`, `divide` | the counts, times what each kind of operation costs on this chip | modelled |
| the rest | `unexplained` | |

The GPU's clock moves between 338 and 1338 MHz with its load. So a loop of known length runs beside every sample, and shares are worked out in units of that loop.

**Lines.** Apple's tools export no time for a source line, so there is none here. A line's share of `memory` is measured by switching off its access. Its share of arithmetic is modelled, and
the record says which.

**The predicted range** is an assumption: at best the whole cause goes and half of the rest with it, at worst 40% of the cause. "At best" was first the cause and 15% of the rest. The fixes of the
tuning cases often did better than that, because they removed other work too, so it was widened before any held-out case was run.

What the chip can do was measured the same way: [chips/m3-gpu.json](../chips/m3-gpu.json), or `python3 explorer.py chips m3-gpu`.

## Made-up inputs

A `.metal` file doesn't say how it is started. Whole numbers become the number of threads (in two dimensions the width, or the height when the name says so), fractions 0.5, buffers random values, and
buffers of whole numbers random places below the number of threads. A buffer is as long as the kernel reaches, which the counting copy measures. The grid is 1,048,576 threads. Change any of it with `--set` and `--threads`.

## The screen uses this GPU too

- The first run is small and has a guard that ends any loop after 131,072 turns, or a million once that is known to be quick. The grid then grows step by step, and stops before a dispatch could take 60 ms (200 ms when you give the threads).
- A loop that ends only when memory says so keeps its guard for good.
- At most 2 GB of memory.

## Whole programs

A small library is loaded into the program and notes each command buffer: when it was handed over, ran, and was known to be done, and which kernels it held. Every moment is then one of four things:
the GPU ran kernels, only copied (`transfer`), stood idle with work on its way (`launch`), or had been given nothing (`overhead`).

- The program is run twice, once without the library. With `--once` it is run once, watched.
- Metal gives one time for a command buffer. When several kernels share one, their times are told apart only if the mixes differ enough. Otherwise they are named together.
- Why a kernel is slow inside isn't seen, so the time in kernels is `unexplained`. Ask about its `.metal` file.
- macOS keeps the library out of Apple's own programs, scripts started through `/usr/bin/env`, and apps with a hardened runtime. The answer says so.
- PyTorch isn't installed here, so MPS hasn't been tried.

## Energy

Joules come from macOS's own estimate for the whole GPU (private, see above). It includes the screen and every other program on the GPU, and not the memory's energy. For a kernel, it is repeated without a pause for a
third of a second, because the count changes only every 8 to 25 ms.

## Limits

- Memory shares split at 1 MB, which stays in the M3's shared cache. Another chip's caches may be smaller.
- If the Xcode chosen with `xcode-select` lacks the Metal compiler, as Xcode 26 does until it is downloaded, another Xcode in /Applications is used for this process alone.
- No textures, ray tracing or indirect arguments in kernels, and none that uses buffers 28 to 30. Function constants need their defaults.
- An access whose buffer can't be worked out, such as a pointer kept in memory, isn't switched off. The answer says how many there were.
- The changed copies are compiled anew, so Apple's compiler may treat them differently. When the copy with masks is over 15% slower than your kernel, the answer says so.
- Only the M3's costs were measured. On another chip the arithmetic is unexplained until you run `metal_facts.py --turn` until it ends with 0.

## How well it does

23 planted programs with one known cause each were written before anything was measured: 11 to tune with and 12 held out. They were graded once, on an M3 on 25 December 2026. **The grade is not
passed.** Run it yourself with `python3 perf/check.py metal --grade`.

| Check | Held-out result | Needed |
| --- | --- | --- |
| Right main cause | 9 of 12 | 11, and every healthy one (both were right) |
| 95% of the time explained | 11 of 12 | all |
| Answer within 10 s | the slowest took 2.3 s | all |
| The fix won inside the predicted range | 6 of 10 | all |

| Missed | Expected | Said | Why |
| --- | --- | --- | --- |
| `rays` (and `checker`, a tuning case) | `divergence` | `compute`, with divergence at 47% | Half of the lanes were idle, so the two shares are nearly equal. The fix took 47% off, as the divergence share says, but it isn't the largest share |
| `relay` | `sync` | `occupancy`, and `memory` in a second run | It takes 0.06 ms, and leaving its 64 barriers out saved only 18%. The planted fix gave no measurable gain either, so the planted kernel is weak |
| `tail` | `imbalance` | `occupancy`, 25% unexplained | A fault: the grid stopped growing at 4,096 threads, before the uneven part showed. **Mended after the grade**, and right since, but it no longer counts as held out |

Two more were named right, but their fixes didn't show it: `tickets` got no faster, and `columns` only 10%, because its fixed version still reads 64 MB from memory. No expected answer was changed.

**The answer says when to trust it less**, in its first lines and with the reason under "Keep in mind", in the command, on the page and to agents:

- when the first cause is `sync`, `imbalance` or `divergence`;
- when a dispatch takes under 0.1 ms;
- when the first two shares are less than 10 points apart. Then the answer names both causes. The reason is the tuning case `checker`: its fix saved 48% and divergence was given 44%, so a share can be
  off by about 5 points, and the difference of two shares by about 10. The next closest pair among the tuning cases was about 50 points apart.

This rule was written down on 25 December 2026, before any kernel for a second grade was seen. It changes the words only. The causes stay in the order of their shares, and the grade still counts only the
largest one, so `checker` and `rays` still count as missed.

So trust `memory`, `l1_miss`, `occupancy`, `divide` and `compute` most, with these numbers behind them, and look at the shares rather than only the first cause when two are close. A dispatch under
0.1 ms gives unsure shares.

**A fault in Apple's compiler** (Metal 32023.368) was found on the way. Where two branches meet and each leaves another constant, a SIMD group's lanes were all added to one side. The counting copy now
avoids that pattern, and counts that can't be right are refused.
