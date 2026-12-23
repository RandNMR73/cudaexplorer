# The CPU backend

Says why a C or C++ function, or a whole program, is slow on this Mac. It needs an Apple chip and the full Xcode; no root, and the
file isn't changed.

    python3 explorer.py why sum.c:average         # one function, with made-up inputs
    python3 explorer.py why program.c             # a file with a main, as it is, threads included

## Where the numbers come from

| Number | How |
| --- | --- |
| cycles and instructions of each thread | exact: macOS counts them for every thread, performance and efficiency cores apart |
| mispredictions, page-table misses | hardware counters, sampled every 0.25 to 1 ms by an instrument the tool builds with Xcode |
| which core, which line | the same samples |
| lock waiting, threads finishing early | timed inside the program by a small library linked beside it |
| which cache served an access, and lines two cores fight over | **simulated**: the program is built a second time to report its addresses, which are replayed through caches of this chip's sizes |
| the time a loop needs with everything at hand | **modelled**: a small out-of-order core with this chip's measured latencies and widths |
| what each event costs | measured on this chip by `calibrate.c`, kept in `costs/` or measured on the first run |

A wait gets at most its count times its measured cost. Waits overlap in this core, so if they come to more than the time there is, each
gets its part. If they come to less, the rest is `unexplained`.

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
- Most of the wait is Xcode's recorder starting and saving. When a function is one loop whose instructions account for its exact cycles, the first
  sentence is shown before that, after a second or two.
- Time in system libraries and the kernel is `unexplained`, except for locks.
- A program is run three times in a sandbox (four when samples were lost): recorded, plain, and with its addresses watched. It can't write outside a temporary folder, use the
  network or read your home folder, so a program that needs its data files will fail.
- A function's arguments must be numbers or pointers to numbers. For others, give a file with a `main` that calls it.
- Made-up sizes fit in the first cache. Give your own (`n=1000000`) to see what memory costs.
- Not covered: x86, Python, C++ templates and methods, OpenMP, Grand Central Dispatch, and programs with several source files.
