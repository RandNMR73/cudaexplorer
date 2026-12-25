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
| its line | 64 bytes | 64 bytes | measured; `sysctl` says 128, which holds for L2 |
| its placing | 256 sets of 8 | 128 sets of 8 | measured: 8 lines 16 KB (8 KB) apart fit, 9 don't |
| its latency | 4.0 cycles | 4.0 cycles | measured |
| read by one core | 47.6 bytes a cycle | 30.8 | measured |
| L2, shared by four cores | 16 MB | 4 MB | documented: `sysctl` |
| its latency | 18.2 to 20.3 cycles on cores 4 and 5, 22.4 to 25.0 on cores 6 and 7 | 14.5 to 16.0 cycles | measured, from a page at a time to any order; see below |
| read by one core | 29.1 bytes a cycle | 14.8 | measured |
| its ways | not known | not known | two ways of looking gave answers that didn't repeat |
| first TLB | 160 pages | 192 pages | measured |
| second TLB | 3,136 pages | 2,112 pages | measured by the instruction atlas; it agrees with what is seen here |
| system cache | not known | not known | neither documented nor visible: past L2 the latency climbs, without a step |
| memory | 116 cycles a page at a time, 368 in any order | 145 a page at a time, 271 in any order | measured, finding the page included: 48 MB, and 24 MB from an efficiency core, where only six samples each lie between 141 and 179, and 149 and 388 |

### L2 has no one latency

Every figure here is the middle of its samples, on a Mac whose load was under 8 when each part began. Every sample is kept in `cache/samples/apple_m3.jsonl` with the core it ran on. The first figure of a pair is
for cores 4 and 5, the second for cores 6 and 7.

**It depends on the core.** Cores 4 and 5 get a line from L2 about 4 cycles sooner than cores 6 and 7, whatever the order. Three rounds, at 00:20, 00:50 and 03:20 on 2026-12-24, gave the same answer, with none,
one or three other cores kept busy. macOS chose the core each time; nothing was pinned. One Mac was measured, and why two of its cores are nearer isn't known. The efficiency cores show no such
difference, on 17 samples.

**It depends on the order.** 1 MB, all of it within reach of the first TLB, the lines shuffled within so many pages before the next pages come:

| Pages | 1 | 2 | 4 | 8 | 16 | 32 | 64 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| cycles | 18.2 / 22.4 | 18.7 / 22.9 | 18.8 / 23.2 | 19.2 / 23.5 | 19.4 / 24.3 | 20.3 / 23.9 | 19.9 / 24.6 |

**Finding the page comes on top.** The same 1 MB of lines, in any order, spread thinner over more pages. The first TLB holds 160:

| Pages | 128 | 160 | 192 | 256 | 384 | 512 | 768 | 1,024 | 1,536 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| cycles | 19.9 / 24.6 | 20.2 / 24.2 | 21.2 / 25.7 | 22.1 / 27.3 | 24.0 / 28.5 | 24.9 / 29.3 | 25.5 / 30.0 | 26.2 / 30.8 | 26.5 / 30.9 |

That is 6 to 7.4 cycles for each page the first TLB lacks. The model counts 6.0, measured on its own.

**It hardly depends on how full L2 is, up to 12 of its 16 MB**: a page at a time, 18.2 / 22.4 cycles at 1 MB and
19.1 / 23.2 at 12 MB; in any order within 128 pages, 19.9 / 24.7 and 21.7 / 26.4. From 14 MB on the samples spread out, up to memory's own latency.
The curves are on the page and in the chip's file.

**Not explained:** why a page at a time is 2 cycles quicker; the 1 cycle or so a missing page costs beyond 6; and what happens from 2,048 pages on, where single samples lie anywhere from 25 to 200 cycles
although the second TLB should still hold them. Nothing was fitted to close these gaps.

### The first caches work in lines of 64 bytes

A prediction that failed led to this. macOS reports one line size, 128 bytes, and the model used it for every cache. But a loop that reads two words of each line, 64 bytes apart, took half as long again as
predicted. `half-p` and `half-e` ask why, with 20 samples a case:

| | Performance core | Efficiency core |
| --- | --- | --- |
| two words of a line, 8 or 56 bytes apart | 12.1 / 14.6 cycles a load | 10.4 to 11.0 |
| 64 or 120 bytes apart | 19.9 / 24.8 | 16.9 to 17.1 |
| the same, the second word 256 (128) lines later | 20.0 / 24.5 | 16.7 to 17.0 |
| 1.5 times as many first halves as there would be places for 128 bytes | 12.3 at least | 14.3 at least |
| the same count, half of them second halves | 4.0 in 10 of 20 samples | 4.0 in 18 of 20 |

So 64 bytes come at a time, and each half has a place of its own. On a performance core the last row scatters, 4 cycles or 8 to 18. So does 96 KB read the plain way, which fits by any account: 4 cycles in 11 of 20
samples and 10 to 14 in the rest. Why isn't known. Whether cores take 64 or 128 bytes from each other wasn't looked at: keep what threads write 128 bytes apart.

### Two things worth knowing when you write a loop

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

Each load needs the one before, except where it says otherwise. The model's figure is each level's answers times its measured latency, and 6 cycles for every page the first TLB lacks. No figure was
fitted to these loops. Measured is the middle call of those that stayed on one core, about 100 to 250 a group (21 and 23 for the last of the seven). Inside means between the two ends, give or take 1%.

### Seven loops predicted first

    python3 cache/compare.py predict | time NAME ... | report

The ranges stand in `cache/predictions.json`, committed (91f1186) before any of these had run. `time` refuses a loop that has no prediction. Every call is in `cache/samples/apple_m3-loops.jsonl`. Cycles an access:

| Loop | Cores 4 and 5: predicted | measured | | Cores 6 and 7: predicted | measured | |
| --- | --- | --- | --- | --- | --- | --- |
| 320 KB, page by page | 16.80 to 20.30 | 18.04 | inside | 20.59 to 25.00 | 22.17 | inside |
| a word of 32 KB and a line of 512 KB in turn | 11.44 to 13.93 | 11.41 | inside, within the 1% | 13.65 to 16.79 | 13.55 | inside, within the 1% |
| 768 KB, two words of each line | 11.09 to 12.15 | 18.53 | **52% above** | 13.18 to 14.50 | 22.81 | **57% above** |
| 14,000 lines on 700 pages | 22.88 to 25.00 | 25.14 | inside, within the 1% | 27.08 to 29.70 | 29.57 | inside |
| 3 MB, every fifth line | 18.27 to 20.53 | 20.14 | inside | 22.47 to 25.23 | 24.84 | inside |
| 9 MB in any order | 22.54 to 24.64 | 26.30 | **7% above** | 26.74 to 29.34 | 32.49 | **11% above** |
| 12 MB, eight pages at a time | 18.25 to 20.35 | 27.44 | **35% above** | 22.45 to 25.05 | 30.73 | **23% above** |

**Four of seven fell inside, on both groups of cores.** The third found the line size wrong, see above. The last two use more than half of L2, and their calls scatter: something the model lacks. The Mac's load rose
from under 8 to 23 while the last one ran, and all four cores share L2, so other programs may be part of it. That wasn't tested. Measured by itself on a
quiet Mac, L2 with 12 MB in use answers in 19 to 22 cycles on cores 4 and 5, so fill alone doesn't explain the misses.

### Two more, for the corrected line

Predicted with lines of 64 bytes and committed (9df2814) before they ran:

| Loop | Cores 4 and 5: predicted | measured | | Cores 6 and 7: predicted | measured | |
| --- | --- | --- | --- | --- | --- | --- |
| 5,000 records of 96 bytes, two words 64 bytes apart | 16.45 to 18.45 | 17.23 | inside | 20.14 to 22.62 | 21.03 | inside |
| 3,000 pieces of 128 bytes, four words of each | 10.69 to 12.15 | 12.13 | inside | 12.67 to 14.50 | 14.34 | inside |

All nine have run now, so none can be proof again. A new claim needs a new loop.

### The older loops

These shaped the model, so they show how it fits, not that it is right. The model's column was worked out anew with today's figures; the measured one is from 2026-12-23: the quickest run on a performance core,
on a busy Mac, without the core's number. The three below the line were predicted before they ran, with the figures of that day: one fell inside (10.82 to 17.50), two took 17% and 23% longer than predicted
(8.74 to 8.87, 18.52 to 18.53). Those misses led to the measurements above.

| Loop | Modelled today | Measured | |
| --- | --- | --- | --- |
| fits L1, 112 KB | 4.00 | 4.02 | |
| exactly L1, 128 KB | 4.00 | 4.23 | 4.01 in an earlier round |
| 32 of the 128 sets in use have nine lines for eight places | 4.86 to 9.73 | 6.21 | inside |
| every set in use has nine | 7.16 to 25.00 | 9.14 | inside |
| twelve lines, all for one set | 12.49 to 25.00 | **11.63** | 7% below; 10.64 in an earlier round |
| 256 KB in any order | 15.50 to 25.00 | 14.75 | 5% below; 17.31 in an earlier round |
| fits L2, 4 MB | 20.45 to 27.26 | 24.37 | inside; 23% above the old figure |
| over L2, 24 MB | 77 to 368 | 364 | inside, at the dear end. The middle of nine runs is 433 |
| 32 MB read in order | 30 to 100 | **1.60** | nothing waits: fetched ahead, and many loads at once |
| two threads, one line | 11.10 to 14.50 | **2.10** | 0.34 ns an access, as without sharing |
| two threads, two lines | 4.00 | 1.71 | nothing waits |
| *predicted 2026-12-23:* eleven lines for each set of eight | not worked out again | 11.69 | |
| 24,576 words in 192 KB, any line may come next | not worked out again | 10.34 | |
| 3 MB in any order | not worked out again | 22.71 | |

What it all comes to:

- **What hits L1 is right**, and up to half of L2 the chip fell inside the range in all six loops predicted with the right line size.
- **With more than half of L2 in use, expect more than the range says**: 7 to 35% in two loops.
- **The range is wide**, because it holds two kinds of core place and every order of visiting. Knowing the core halves it.
- **The sum of the waits isn't a run time.** Loads that don't wait for each other overlap, and even steps are fetched ahead.
- **False sharing is shown where it can happen, not what it costs.** The model hands the line over at every access. A core seems to get many turns before it goes.

## Another chip

Write its levels as [cache/FORMAT.md](../cache/FORMAT.md) says, check them with `python3 cache/check.py ID`, and the page and the command show them. Neither knows
a chip by name. On another Mac, `python3 cache/measure.py` with the names of the parts, then `write`, makes the file.
