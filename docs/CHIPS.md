# Chip facts, and asking the chip

Two things for understanding a chip: a page of everything that is known about it, and a way to find out more.

![The Apple M3's memory: load latency and read speed by size on both kinds of core, with a question being answered beside it](chips-m3.jpg)

## What a chip is made of

Open `/chips/` in the explorer, or:

```sh
python3 explorer.py chips                                  # every chip here
python3 explorer.py chips apple_m3 --unit p_core           # one unit and what is in it
python3 explorer.py chips apple_m3 --kind unknown --json   # what isn't known yet, for other programs
```

Below the units stand the chip's memory levels and the parts an instruction goes through in its core, where somebody has filled them in. Open a row for every value and its source. `--unit memory` or `--unit pipeline` gives only those. A chip whose die has a page of its own links to it, and the die links back.

Each fact is **measured**, **documented**, **modelled** or **not known**, and says where it comes from. A measured one also has its spread, its day and the chip it ran on. A number that the CPU page shows as well, such as the time of an L2 load, is the same one on both; what another way of measuring gave stands in its note. A gap is written down with its reason, so nobody takes it for a zero. Facts about instructions lead to the [instruction atlas](CPU_ATLAS.md).

To add a chip, write `chips/ID.json` as [chips/FORMAT.md](../chips/FORMAT.md) says and run `python3 chips/check.py ID`. The page needs no change.
`python3 chips/sources.py ID` looks for the file's numbers on the pages it names, and needs the network.

`python3 chips/measure_mac.py` writes the file for the Apple chip in your Mac. It takes 10 to 30 minutes, best while the Mac is idle. What the Mac was too busy for is asked again when you run it again.

On a Mac that others are using too, ask in turns. Each takes about a minute, saves what it measured, and the next goes on from there. It ends with 1 when nothing is left:

```sh
while python3 chips/measure_mac.py --turn; do sleep 1; done
```

With a lock that jobs share, put it around the one turn and not around the loop.

Two more commands fill the same file:

```sh
python3 chips/bandwidth.py                 # how much 1 to 4 cores of a kind read, write and copy at once, for 50 seconds; run it until it says "all asked"
python3 chips/elsewhere.py                 # put that in, and whatever core/chips or cache/chips knows and this page doesn't
```

On the M3, reading scales with the cores as long as each stays in its own L1: 173 GB/s for one performance core and 669 for four. **Writing doesn't**: one writes 103 GB/s into its own L1, and four together 91. Efficiency cores do scale, from 25 to 87.
**Why isn't known.** The writes don't simply go on to L2: that takes 69 GB/s, and four cores that copy inside L1 write up to 245. The loop that only writes stores the same values again and again into 64 KB, the copy into 32 KB.
From memory, one performance core already reads 64 GB/s and four read 69. Apple states 100 for the whole chip; four cores that copy came to 92.
These are the best samples, taken while other programs ran; the page gives the spread and the middle one too. A sample counts only when no thread strayed to the other kind of core. Of 4,052 taken 947 did, and only those are kept in `chips/samples/`.

`chips/tests/test_chips.py` fails when a page says "not known" of something another file here has a value for.

## Ask the chip

A few instructions go in; how long they take comes out, measured several times on this Mac. Only Apple silicon can be asked so far.

```sh
python3 explorer.py ask 'add x4, x4, x5'                          # an add that waits for the one before: 1 cycle
python3 explorer.py ask 'ldr x0, [x1, x0]' --size 16K..64M        # a load's latency as memory grows: each cache is a step
python3 explorer.py ask 'str x4, [x1]; ldr x4, [x1]'              # a store read back
python3 explorer.py ask '.rept {n}; add x4, x4, x5; .endr' --sweep n=8..64:8 --copies 1
```

| What you find | |
|---|---|
| `x1`, `x2`, `x3` | The memory, its size less 1, and its size (`--size`, 16K when left out) |
| `x0` | An offset into the memory. It keeps its value from one pass to the next and between samples |
| The memory | A ring: every `--step` bytes (a cache line when left out) stands the offset of the next place, in random order. Offsets are small numbers, so hardware that follows pointers in memory sees none |
| `x4`–`x15`, `x17`, `x19`–`x28`, `v0`–`v31` | Ones, to use as you like |
| `x16`, `x18`, `x29`, `sp` | Taken by the loop and by macOS |

`{n}` in the text is replaced by the number swept. `1,2,4` is a list, `100..800:50` goes in steps of 50, and `16K..64M` doubles, with a point halfway. `--setup` runs once before the loop. `--cores P` or `E` asks one kind of core.

The answer is in cycles for one copy of the instructions. Copies are added until a pass has about 96 instructions, so that the loop's own two hardly count; `--copies` sets the number.

### When it won't answer

macOS counts each thread's own cycles, so time that other programs take is never in the answer. What they do to shared caches and memory is, and it only ever adds. So every point is measured in separate rounds of seven samples, beside an add whose cost is known. The answer is the lowest one that two rounds agree on within 8%, and points without one are measured again for up to 45 seconds. Then:

| What it saw | What it does |
|---|---|
| The add with a known cost came out wrong, or most points gave a different answer each time | Refuses |
| Sizes beyond L1, and other programs kept more than 60% of the cores busy | Refuses. Above 25% it warns. Rounds from busier moments don't count |
| Some points didn't hold still | Marks them |

A refusal names the busiest programs. `--anyway` shows the numbers all the same, marked as not to be trusted.

The instructions run in a sandbox without network, and can write only to their own temporary folder.

## For agents

The [performance server](PERF.md) has two tools. `chip` lists the chips, or gives a chip's facts by unit, kind or words. `ask_chip` takes the same as the command above and returns every point with its spread, a warning when there is reason for one, and the command that asks again.
