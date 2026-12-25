# Designing a small accelerator

For designs of your own, see [the chip design suite](CHIP_SUITE.md).

`abacus` is a matrix accelerator small enough to read whole: about 320 lines of SystemVerilog. Change its parameters, and it is built again from
that source, run on a matrix multiply, checked, and explained cycle by cycle.

**The cycles are exact for this design in simulation. They are not measurements of a chip.** Main memory is a model with a stated bandwidth and
latency. Clock speed, power and area aren't known here and none is shown: a larger grid may need a slower clock, and this can't say so.

![The chip, how busy each part of it was, what the grid did in every cycle, and a sweep of the banks](chip-dark.jpg)

Needs [Verilator](https://verilator.org) 5 or later and a C++ compiler, as [the RTL view](PERF_RTL.md) does.

## Use it

    python3 explorer.py chip show GRID=16                         the parameters, and what this version is made of
    python3 explorer.py chip run 64x64x64                         run it, and say what holds it up
    python3 explorer.py chip run 64x64x64 BANKS=1
    python3 explorer.py chip compare 64x64x64 OVERLAP=0 OVERLAP=1  what starting tiles behind one another saves
    python3 explorer.py chip compare 64x64x64 default BANKS=1 MEM_BW=32,MEM_LATENCY=10
    python3 explorer.py chip sweep 128x128x128 GRID --values 4,8,16,32
    python3 explorer.py chip commands 16x8x16                     the list of commands. Nothing runs
    python3 explorer.py chip source grid.sv                       the Verilog
    python3 explorer.py chip open 64x64x64 GRID=16                the page, with this design run

`--json` gives data. `64x64x64` is M x K x N, for C (M x N) = A (M x K) x B (K x N). After a run, `python3 explorer.py rtl rows last 0 160` and the
other [`rtl` commands](PERF_RTL.md) follow it cycle by cycle.

The page is at `/chip/abacus.html` in the explorer, and **Change its parameters** on the Abacus design leads to it. Its address holds the work and the parameters that aren't at their defaults, so a link gives the same run
again. **Follow the cycles** opens the same run in the RTL view, with its commands and signals.

## The chip

    main memory <--> data mover --> scratchpad, in banks --> grid --> finished sums --> data mover

| | |
| --- | --- |
| Grid | GRID x GRID units; each multiplies two int8 numbers and adds to its own int32 sum. Numbers of A move right and numbers of B move down, one unit a cycle, so a tile's last step needs 2 x GRID - 1 more cycles to cross |
| Scratchpad | rows of GRID bytes. Each bank gives or takes one row a cycle; the mover goes first |
| Data mover | one load or store at a time, at most one row a cycle |
| Commands | `load`, `mul`, `store`, `wait` and an end, started in order, one a cycle. A load can run beside a multiply. The mover can take a store before its sums are ready, and holds it until they are |
| Finished sums | a second register beside each sum, from which a store sends them row by row while the grid works on the next tile |
| Main memory | a model: MEM_LATENCY cycles to the first bytes of a load, then at most MEM_BW bytes a cycle |

| Parameter | Values | Default |
| --- | --- | --- |
| `GRID` | 2, 4, 8, 16, 32 | 8 |
| `PAD_KB` | 1 to 256, by doublings | 16 |
| `BANKS` | 1 to 64, by doublings | 4 |
| `MEM_BW` | 1 to 128 bytes a cycle, by doublings | 16 |
| `MEM_LATENCY` | 1 to 1000 cycles | 40 |
| `OVERLAP` | 0 or 1 | 1 |

A combination that can't work is refused with the reason, such as more banks than the scratchpad has rows. Each version is built once and kept; the
40 newest stay.

M, K and N go from 1 to 256 each. Work that would take more than 300,000 multiply steps or 16,384 commands is refused, which happens to large matrices on a small grid or scratchpad.
[`tiler.py`](../perf/backends/rtl/designs/abacus/tiler.py) cuts it into tiles and writes the commands. It loads the next panel beside a multiply where it
can, and loads a panel again only when the scratchpad can't keep it. It is an ordinary greedy order, not the best one possible.

## Tiles that overlap

With `OVERLAP=0`, a tile's sums must have crossed the whole grid before a store copies them aside, and only then can the next tile start: 2 x GRID cycles or more are lost
for each tile. With `OVERLAP=1`, the next tile's first step enters right behind the last one's last step. Each unit puts its own sum aside in the cycle it finishes it, which is
always before the next tile's numbers reach it.

This needs no more multipliers and no more sum registers, only one more bit with each of A's numbers to mark a tile's last step: 100 bits on an 8 x 8 grid, and
1,552 on 32 x 32. A choice of what to copy in front of each finished sum, and a little control, are not counted.

What limits it is the way out. A tile's sums need GRID rows in the one data mover, and a new tile may not put its sums in their place before they have left. So a tile with few steps now waits
for the store of the one before. That has names of its own: "this tile is so short that the last one's sums aren't ready to go", and "the last tile's sums are still going out".

| Simulated cycles | `OVERLAP=0` | `OVERLAP=1` | |
| --- | --- | --- | --- |
| 64x64x64 | 5,955 | 5,168 | 1.15x |
| 128x128x128 | 39,299 | 36,026 | 1.09x |
| 128x8x128 | 7,699 | 5,891 | 1.31x |
| 128x8x128, `MEM_BW=32` | 7,459 | 4,803 | 1.55x |
| 128x128x128, `GRID=32` | 10,035 | 10,035 | none: main memory is in the way |

It is on by default, because it was never slower in any pair of runs here and costs so little. The held-out sets before it were run without it.

## What it says

Every cycle of the grid has one reason: the first of the design's rules that held.

| Cause | Here |
| --- | --- |
| `compute` | a step of a multiply |
| `divergence` | the part of such a step in which units had no numbers, because the tile is smaller than the grid |
| `memory` | main memory's latency or bandwidth |
| `transfer` | the data mover's one row a cycle, where main memory could give more |
| `sharing` | a bank conflict |
| `dependency` | the last steps are still crossing the grid, or their sums aren't ready for a tile that follows |
| `frontend` | command order |
| `launch` | starting and stopping |

A cycle that no rule fits is `unexplained` and is never shared out. When the grid waits for the mover and for its own last steps at once, the cycle goes to the one
that ends later. The part of a load that a multiply hides isn't counted, though it makes the load end later; when latency is a large part of the loads'
time, the advice says so.

"At least" is the larger of two limits: every multiplier working in every cycle, and the mover moving the bytes these commands ask for.
A sweep "helps up to" the last value whose step still saves 5% of the cycles. Counts of multipliers, scratchpad bits and registers are worked out from the parameters.

An example, on 128x128x128: going from GRID=16 to GRID=32 is 4 times the multipliers and only 1.14 times as fast (11,403 to 10,035 cycles),
because the grid then waits for main memory in 79% of the cycles. With MEM_BW=64 and PAD_KB=64 as well it takes 3,116.

## Is it right

Every product is compared with one worked out by the definition from the matrices as they were made, with no knowledge of tiles. A wrong result is an error and
gives no cycles. The multiplies done are counted in the hardware and must be exactly M x K x N.

    python3 perf/backends/rtl/tests/test_chip.py                  a few minutes the first time
    python3 perf/backends/rtl/tests/test_chip.py --held-out       the runs whose main cause was written down first
    python3 chip/tests/test_page.py                               the page, in a Chrome of its own

[`held_out.json`](../perf/backends/rtl/designs/abacus/held_out.json) has three sets of runs with the main cause expected of each, committed before
they were run. The first set matched 7 of 8. The miss, 64x8x64, showed a fault in how two waits at once were named; after that was fixed, the first set gives 8
of 8, which is no longer a fair test. The second set was written with the fix in place and matched 8 of 8. The third, 10 runs with
`OVERLAP=1`, was written before the hardware for it, with a range for how much faster each would be: 10 of 10 causes and 10 of 10 ranges. The same author wrote the design and the expectations.

## Change more than the parameters

The design is [`perf/backends/rtl/designs/abacus`](../perf/backends/rtl/designs/abacus): `grid.sv`, `chip.sv`, and `top.sv` with the memory model and the signals that
name each wait. An edit is built on the next run, and its product is checked like any other. [The RTL view's document](PERF_RTL.md#add-a-design) says what `design.py` may hold.
