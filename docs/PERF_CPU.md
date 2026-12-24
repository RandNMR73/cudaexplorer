# The CPU backend

Says why a C or C++ function, or a whole program, is slow on this Mac. It needs an Apple chip and the full Xcode; no root, and the
file isn't changed.

    python3 explorer.py why sum.c:average         # one function, with made-up inputs
    python3 explorer.py why program.c             # a file with a main, as it is, threads included

## Where the numbers come from

| Number | How |
| --- | --- |
| cycles and instructions of each thread | exact: macOS counts them for every thread, performance and efficiency cores apart |
| the system's own time (page faults, calls) | exact: macOS keeps it for every thread |
| mispredictions, late instructions, page-table misses | hardware counters, sampled every 0.25 to 1 ms by an instrument the tool builds with Xcode |
| which core, which line | the same samples |
| lock waiting, threads finishing early | timed inside the program by a small library linked beside it |
| which cache served an access, and lines two cores fight over | **simulated**: the program is built a second time to report its addresses, which are replayed through caches of this chip's sizes |
| the time a loop needs with everything at hand | **modelled**: a small out-of-order core with this chip's measured latencies and widths |
| what each event costs | measured on this chip by `calibrate.c`, kept in `costs/` or measured on the first run |

A wait gets at most its count times its measured cost. Waits overlap in this core, so if they come to more than the time there is, each
gets its part. If they come to less, the rest is `unexplained`.

A load that misses both the page tables and the first cache pays for both, so each cause gets its own count times its own price: a first-level
page-table miss about 7 cycles, a page walk about 32, a line from the second cache about 17. Those prices moved between calibrations (page
walks by a third, shared lines and locks by 30%, others by 5 to 15%), so a price is a range: time left over may still belong to the events that
were counted, up to the top of their ranges. When the first two causes are closer than that, the answer names both and says so.

`branch` is wrong guesses. `frontend` is the cycles in which no instruction arrived although the guesses were right, which is what many short jumps
cost. A wrong guess leaves about 9.8 such cycles itself (measured with a loop of random branches); those stay with `branch`.

A function's cycles are taken on performance cores only, even when the system moves the thread: macOS counts the two kinds of core apart.

**The predicted range.** Low: the fewest cycles the same operations could take on this chip's units, and never more than the other causes leave;
less two standard errors when there are few samples. For several threads it is in time, so it also leaves out what the threads lost to other
programs and to efficiency cores. High: an assumption, that a fair try removes at least 40% of the cause.

## A busy Mac

Every record has `target.load`, before and after, and `target.reliable`. The answer starts with "Not reliable" when the threads were kept off the cores
for over a quarter of their time, over 35% of the samples belonged to other programs, most of the program ran on efficiency cores, or the recorder
lost most samples twice. The causes that were seen are still listed, but don't act on them. `prove` uses the pairs of runs that were held back least.

## Counters that are not used, and why

| Counter | What calibration showed |
| --- | --- |
| `L1D_CACHE_MISS_ST` | about one a store even when every store hits |
| `L1D_CACHE_MISS_LD` | counts loads, not lines, so a loop that streams counts several for each line |
| `MAP_STALL` | any stall at all; it names no cause |
| `MAP_*_UOP` | include work thrown away after a misprediction |
| cycles or instructions as the sampling trigger | the recorder never finishes; the tool refuses it |

## Limits

- Causes come from the performance cores. Time on efficiency cores is assumed to split the same way, and the record says how much there was.
- Another program sharing a core pollutes a sample. Samples that disagree with the thread's exact count are left out, and the record says how many.
- On a very busy Mac (a load of 40 or more on 8 cores) Xcode's recorder loses samples, sometimes all of them. The tool then records once more, and
  says so if that fails too. Such a load also changes the program: threads that rarely run together rarely fight over a line.
- Most of the wait is Xcode's recorder starting and saving. When a function is one loop whose instructions account for its exact cycles to within
  5%, nothing is left for a counter to explain, so nothing is recorded and the full answer takes a second or two. Pass the option `record` to record anyway.
- When five or more whole-number operations a turn hang on a counter that changes every cycle, a turn that should take 1 cycle takes 1.4 to 1.7
  here; with the same operations on values that don't change it takes 1. Fourteen such operations take only 1.96, so no number of units explains it, and
  no counter names it. That difference stays `unexplained`.
- Xcode's recorder costs about 4.4 seconds around any program on a fairly quiet Mac: 2.0 to start, 0.8 to save, 1.7 to export. Fewer counters or a
  shorter window don't change that. The addresses are replayed during the export.
- Time in system libraries is `unexplained`, except for locks. Time in the kernel is `system`.
- A program is run three times in a sandbox (four when samples were lost): recorded, plain, and with its addresses watched. It can't write outside a temporary folder, use the
  network or read your home folder, so a program that needs its data files will fail.
- A function's arguments must be numbers or pointers to numbers. For others, give a file with a `main` that calls it.
- Made-up sizes fit in the first cache. Give your own (`n=1000000`) to see what memory costs.
- Not covered: x86, Python, C++ templates and methods, OpenMP, Grand Central Dispatch, and programs with several source files.
