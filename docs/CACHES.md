# Cache levels

What memory a chip has between a program and its main memory, and what one call of your program does to each level: which accesses each level
answered, why the rest missed, in which line of code, which array, which set.

    python3 explorer.py cache                              # this Mac's levels, without a program
    python3 explorer.py cache --chip list                  # the chips there are
    python3 explorer.py cache --chip gfx942                # another chip's levels
    python3 explorer.py cache FILE[:FUNCTION]              # one call, through this Mac's caches
    python3 explorer.py cache FILE --core e_l1d            # from an efficiency core
    python3 explorer.py cache FILE --set p_l1d.ways=4      # what if? also size, line and the other fields
    python3 explorer.py cache FILE -n 100000 --warm        # another size; a second call, after the first has filled the caches
    … --json                                               # everything the view knows

On the page it is the tab Cache levels, beside Memory map. It draws the chip before anything has run.

## What is measured and what is modelled

| | Kind |
| --- | --- |
| the addresses, in order, with the instruction and line each came from | measured: the same recording as the memory map ([CPU_DEEP.md](CPU_DEEP.md)) |
| the chip's levels | each value says: measured, documented, or unknown |
| what hit, what missed and why | **modelled**, by `cache/model.py`, from those two |

| Why it missed | On the page | What helps |
| --- | --- | --- |
| never had the line | first touch | touch less, or fetch it earlier |
| too much came in between | too big | smaller blocks, another order of loops |
| too many lines of one set | badly placed | another step or padding: sizes that are powers of two do this |
| another core wrote to the line | taken by a write | keep the threads' data on lines of their own |
| a level below dropped it, and it holds everything above it | pushed out | as for too big, one level down |

The view lists what the numbers leave out. The largest: no prefetching, no overlap between accesses, and L2's ways aren't known, so L2 can't show a badly placed line.

## The Apple M3, measured

`cache/measure.c` does the loads, `cache/measure.py` runs it in parts of under a minute, keeps every sample in `cache/samples/`, and `write` works out
`cache/chips/apple_m3.json`. Cycles are the core's own count for the thread, so another speed or another program's turn doesn't change them. Where a
load waits for the one before, the addresses come from a table of random numbers mixed in, so the core can't guess them.

| | Performance core | Efficiency core | Kind |
| --- | --- | --- | --- |
| L1 data | 128 KB | 64 KB | documented: `sysctl` |
| its placing | 128 sets of 8 | 64 sets of 8 | measured: 8 lines 16 KB (8 KB) apart fit, 9 don't |
| its latency | 4.0 cycles | 4.0 cycles | measured |
| read by one core | 47.6 bytes a cycle | 30.8 | measured |
| L2, shared by four cores | 16 MB | 4 MB | documented: `sysctl` |
| its latency | 17.5 cycles | 13.3 cycles | measured, a page at a time |
| read by one core | 29.1 bytes a cycle | 14.8 | measured |
| its ways | not known | not known | two ways of looking gave answers that didn't repeat |
| first TLB | 160 pages | 192 pages | measured |
| second TLB | 3,136 pages | 2,112 pages | measured by the instruction atlas; it agrees with what is seen here |
| system cache | not known | not known | neither documented nor visible: past L2 the latency climbs, without a step |
| memory, any order | 364 cycles | 278 cycles | measured, finding the page included |

Two things worth knowing when you write a loop:

- **Steps that are powers of two are fetched ahead, others aren't.** A performance core that goes through memory in steps of 1, 2, 4, 8, 16, 32 or 64 lines waits 50 to 200 cycles
  a load; in steps of 3, 5, 6, 7, 10, 12, 20, 24, 48 or 80 lines it waits 320 to 470, as for an address nobody could guess. Every sample agrees but for 3, which lies between.
  Why isn't known. Backwards is as good as forwards. A step of a page or more is never followed.
- **A line that two kinds of core pass to and fro is dear**: 110 cycles there and back between two performance cores, 126 between two efficiency cores, 600 between one of each.

## The model against the chip

    python3 cache/compare.py [NAME] [--json]

Loops made to hit one level each, run for real on a performance core. The model's figure is each level's answers times its measured latency; no figure was fitted to
these loops.

| Loop | L1 misses, modelled | Modelled | Measured | |
| --- | --- | --- | --- | --- |
| fits L1, 112 KB | 0% | 4.00 | 3.96 | |
| exactly L1, 128 KB | 0.1% | 4.01 | 4.01 | |
| 32 of the 128 sets have nine lines for eight places | 27% | 7.61 | **5.96** | the replacement rule, see below |
| every set has nine | 98% | 17.21 | **9.25** | the same |
| twelve lines, all for one set | 100% | 17.50 | **10.64** | the same |
| twice L1, 256 KB | 98% | 17.18 | 17.31 | |
| fits L2, 4 MB | 82% | 15.10 | **19.41** | finding the page isn't in the model: 1.8 of the 4.3 cycles missing. The rest isn't explained |
| over L2, 24 MB | 59% | 175.2 | 176.9 | better than it deserves: what the model leaves out may cancel here. It stops at four million accesses, a little before the end |
| 32 MB read in order | 25% | 93.95 | **1.60** | fetched ahead, and many loads at once |
| two threads, one line | 50% | 10.75 | **2.10** | 0.34 ns an access, as without sharing: a core seems to get many turns before the line leaves it. The model hands it over at every access |
| two threads, two lines | 0% | 4.00 | 1.71 | nothing waits |

Cycles an access, in the lowest of three runs, with the caches as the call before left them. What it comes to:

- **L1, L2 and memory are right to about 1%** where each load waits for the last and the loop either fits a level or is far too big for it.
- **Just past the limit of L1 the model is up to 1.9 times too slow.** It drops the line unused longest. The M3 does something else: for nine lines a set that rule and its cheap form
  (`tree-plru`) miss 98%, first in first out 25%, chance 22%, and the time measured fits about 39%. So "badly placed" counts are the worst case.
- **The sum of the waits isn't a run time.** Loads that don't wait for each other overlap, and even steps are fetched ahead.
- **False sharing is shown where it can happen, not what it costs.**

## Another chip

Write its levels as [cache/FORMAT.md](../cache/FORMAT.md) says, check them with `python3 cache/check.py ID`, and the page and the command show them. Neither knows
a chip by name. On another Mac, `python3 cache/measure.py` with the names of the parts, then `write`, makes the file.
