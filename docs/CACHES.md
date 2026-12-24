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

## Two rules where the rule isn't known

When a set is full, one line has to go, and for many chips nobody has published which. The M3 is one: with nine lines for each set of eight its first cache misses less than if the line
unused longest always went, and more than if one were drawn by chance. So wherever a level's rule isn't known, the call runs twice, under both rules, and the page and the command show both ends:
found, missed, why, and cycles. The random draw is always the same one, so an answer repeats. Within 1% they are one number. A rule that is documented, or that you ask for with
`--set LEVEL.replacement=lru`, gives one number too.

**The two ends are guesses, not limits.** That was tested, see below.

## The model against the chip

    python3 cache/compare.py [NAME] [--json]

Loops made to hit one level each, run for real on a performance core. Each load needs the one before, except where it says otherwise. The model's figure is each level's answers times its
measured latency, and 6 cycles for every page the first TLB lacks. No figure was fitted to these loops.

### Three loops predicted first

The model's range was written down and committed (d2ca2ed) before any of them had run. Inside means between the ends, give or take 1%.

| Loop | Predicted | Measured | |
| --- | --- | --- | --- |
| 1,408 lines, eleven for each set of eight | 10.82 to 17.50 | 11.69 | inside |
| 24,576 words in 192 KB, any line may come next | 8.74 to 8.87 | 10.34 | **17% above** |
| 3 MB: 192 pages for a first TLB of 160 | 18.52 to 18.53 | 22.71 | **23% above** |

**One of three fell inside.** In the two misses the rule hardly matters, so the range is narrow, and the chip is slower than both ends. One likely part of it: L2's 17.5 cycles were measured a page at
a time, and in any order it answers in 18 to 20. The rest isn't explained.

### The others

| Loop | Modelled | Measured | |
| --- | --- | --- | --- |
| fits L1, 112 KB | 4.00 | 4.02 | |
| exactly L1, 128 KB | 4.00 | 4.23 | 4.01 in an earlier round |
| 32 of the 128 sets have nine lines for eight places | 4.82 to 7.68 | 6.21 | inside |
| every set has nine | 7.00 to 17.50 | 9.14 | inside |
| twelve lines, all for one set | 12.07 to 17.50 | **11.63** | below; 10.64 in an earlier round |
| twice L1, 256 KB | 14.92 to 17.50 | 14.75 | 1.1% below; 17.31 in an earlier round |
| fits L2, 4 MB | 19.76 | **24.37** | 23% above, as the 3 MB loop |
| over L2, 24 MB | 221 to 364 | 364 | at the strict end. The middle of nine runs is 433 |
| 32 MB read in order | 74 to 94 | **1.60** | nothing waits: fetched ahead, and many loads at once |
| two threads, one line | 10.75 | **2.10** | 0.34 ns an access, as without sharing |
| two threads, two lines | 4.00 | 1.71 | nothing waits |

Cycles an access, in the quickest run that stayed on a performance core, with the caches as the call before left them. The Mac was busy, and the middle run is often 5 to 20% slower than the quickest.
What it comes to:

- **What hits L1 is right**, and so is the direction of everything else. Beyond that, expect the chip to be a fifth slower than the figure, or a little quicker where lines fight for one set.
- **The sum of the waits isn't a run time.** Loads that don't wait for each other overlap, and even steps are fetched ahead.
- **False sharing is shown where it can happen, not what it costs.** The model hands the line over at every access. A core seems to get many turns before it goes.

## Another chip

Write its levels as [cache/FORMAT.md](../cache/FORMAT.md) says, check them with `python3 cache/check.py ID`, and the page and the command show them. Neither knows
a chip by name. On another Mac, `python3 cache/measure.py` with the names of the parts, then `write`, makes the file.
