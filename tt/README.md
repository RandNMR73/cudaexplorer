# Tenstorrent explorer

A bare-metal kernel for one Tensix tile, its RISC-V and Tensix code, and the result from
[ttsim](https://github.com/tenstorrent/ttsim), Tenstorrent's own simulator. Wormhole and Blackhole.

    python3 explorer.py tt-setup                        # once: fetches ttsim's source from GitHub and builds it here
    python3 explorer.py                                 # http://127.0.0.1:8770/tt/
    python3 explorer.py tt tt/examples/early_read.c     # the same as text

It needs Homebrew's `llvm` (Apple's Clang can't build for RISC-V) and a RISC-V linker: Rust's, or `brew install lld`.

## How far to trust ttsim

ttsim lacks some instructions, refuses some modes and doesn't model some hardware behaviour. So nothing here takes it at its word.
[audit/audit.json](audit/audit.json) holds what is known of every instruction, and the page shows it beside your code.
**None of it was checked on Tenstorrent hardware.** There are no timings, because ttsim isn't cycle-accurate.

| Shown as | Meaning | Wormhole | Blackhole |
| --- | --- | --- | --- |
| Matches the docs | every documented mode gave the documented result, on random inputs | 20 | 18 |
| Partly there | right where it ran, but ttsim refuses some documented modes, operands or values, or part of it wasn't compared | 64 | 69 |
| Not in ttsim | the run stops at it | 36 | 40 |
| Not compared | only its encoding, ttsim's source and the issue tracker were read, for the reason shown | 8 | 10 |

Versions: ttsim v1.19.0 (`9460479`), tt-isa-documentation `8c71bed`.

### What was compared

Making the comparison again needs Python 3.10 or later for one file, the documentation's own table of encodings (`Diagrams/Src/Bits32.py`). `audit/drawn.py`
finds one by itself, also when you start on 3.9, and says so when there is none. The explorer doesn't need it.

**The Vector Unit.** `audit/compare.py` takes the pseudocode from Tenstorrent's documentation as it stands, compiles it into one program
with ttsim's own `tensix.cpp`, and runs both on the same registers, flags and configuration: about 124,000 cases on Wormhole and
149,000 on Blackhole, 32 lanes each. No result differed. To show that the comparison can fail, five errors can be planted in the
docs' side, and a test expects them to be found.

**The other units.** `audit/units.py` does the same, one instruction at a time, for the Matrix Unit, the counters (RWC and ADC), the
Scalar Unit's arithmetic, settings writes, semaphores and mutexes, `STALLWAIT`, and handing over source banks. After each run it checks all of
the state ttsim keeps, except its own records for catching missing waits, so a change that shouldn't happen shows too. ttsim finished about 53,000 such cases on Wormhole and about 48,000 on
Blackhole, and both sides waited in about 7,000 and 7,000 more. No result differed, with one exception on Blackhole: ttsim turns on a bias bit for
an address mode's `BiasIncr`, and stops at the next instruction that uses an address mode. `RWCs.md` says only Wormhole has that bit.
Most instructions are "Partly there" because ttsim stops at some documented formats, rows or settings.
Every instruction's model can be given an error, and a test expects each one to be found. The exceptions are `REG2FLOP` and `SETDVALID` on
Blackhole, where the docs promise no result to compare.

Where this is weaker evidence:

- For `MVMUL`, `GAPOOL`, `GMPOOL` and the `ELW` instructions, the pages write the arithmetic as ordinary float. We put in the
  bit-exact functions of `MatrixUnitArithmetic.md`. That step is our reading, and so is what an undefined `Dst` row reads as.
- `STALLWAIT` and `SEMWAIT` were checked for what they latch and for semaphores and source banks, not for waiting on real work.
- State the docs describe and ttsim doesn't keep can't be compared, such as the unpackers' row counters.

**Not compared:** `UNPACR` and `PACR` (their models span many pages and stream through L1), `MOP`, `MOP_CFG` and `REPLAY` (they change which
instructions run), `SFPLOADMACRO` (ttsim always stops at it), `NOP` and `SFPNOP` (nothing to compare), and `REG2FLOP` and
`SETDVALID` on Blackhole. The listing gives the reason.
Where ttsim's authors note in their source that something isn't modelled, the note is shown with its line.

### The bugs ttsim hides

The worst case is code that works in ttsim and not on the chip. `SFPMAD` and its relatives take two cycles. ttsim writes the
result at once. A Wormhole chip lets the next Vector Unit instruction read the old value, and Blackhole waits except for a few reads
its interlock misses. `hazards.py` holds those rules, from "Instruction scheduling" in the docs' `SFPMAD.md`, and marks the line.
See `examples/early_read.c`.

What it can't see: an instruction built while running (`TT_…` rather than `TTI_…`), which the page lists as not checked, and a
pair split by a jump, a label or a call. Other ordering rules between units aren't checked.

### Doing it again

    python3 explorer.py tt --audit      # about 5 minutes, rewrites audit/audit.json

Add what you read on ttsim's issue tracker to `audit/known.json`. For another version of ttsim or the docs, change the pins at the
top of `ttcore.py`, delete nothing, and run `tt-setup` and the audit again. A test fails when the audit and the pins disagree.

## Every instruction, looked up

Click an instruction's name in the listing, or open http://127.0.0.1:8770/atlas/tt/SFPMAD. The [instruction atlas](../docs/CPU_ATLAS.md) that
the CPU explorer uses has all 134 Tensix instructions: their bits on each chip, what they read and write, the documented times, the order to
keep, how far ttsim follows them, and the compute API calls that lead to them. A second set has the RISC-V cores' 84 integer instructions.

    python3 explorer.py isa --isa tt "TTI_SFPMAD(1, 2, 3, 4, 0)"     # one line taken apart
    python3 explorer.py isa --isa tt --find "latency>4"              # a search
    python3 tt/isa/build.py                                          # gathers the facts again, then writes both sets

[isa/facts.json](isa/facts.json) holds what the sources say, and [isa/convert.py](isa/convert.py) puts it in the
[shared format](../isa/FORMAT.md). **No time in it was measured:** they are the documentation's. Where the documentation, ttsim and tt-metal
split a word differently, each has a form of its own. Not there yet: Blackhole's floating point, half precision and vector instructions.

## Which unit, what it waits for, what runs beside it

    python3 explorer.py tt tt/examples/units.c --units          # --json for programs, --chip wh or bh

![The Pipeline tab: a column for each unit, and what each instruction waits for](../docs/tt-pipeline.jpg)

Or the page's **Pipeline** tab. For every Tensix instruction with fixed operands it gives:

- the unit that takes it, or the front-end stage that uses it up (`MOP`, `REPLAY`)
- the earliest cycle it could leave its thread's wait gate, counted from the last label or call
- what it has to wait for, with the instruction that causes it and the page of the rule. A `STALLWAIT` or `SEMWAIT` is taken apart: what it holds, and until when
- which other units may still be working on this thread's earlier instructions at that moment

**All of it is modelled** by [pipeline.py](pipeline.py) from Tenstorrent's documents. Nothing was measured, and ttsim, which keeps no time, isn't asked.
A chip can only be later than the earliest cycle. These have no place in a listing, so they are named without cycles, or left out:

- how fast the RISC-V core pushes, and a unit held by another thread
- when an unpacker hands over a bank, when a semaphore changes, how long L1 takes
- whether two instructions touch the same block of `Dst`
- what a `MOP` expands into, and instructions built while running (`TT_…`). The count starts again after them

**Every stage** in the same tab lists the hardware itself, from a RISC-V core's branch predictor to the packers: sizes, rates and delays, each with its page. The data is `pipeline` in
[chips/](../chips/), written by [pipeline_facts.py](pipeline_facts.py). The FIFO sizes are in Tenstorrent's diagrams only.

## A saved report, closely

The page's **Reports** link opens tt-metal profiler reports: the core grid, one Tensix over time, the networks, and memory. It works without ttsim and
starts with recorded examples. As text: `python3 explorer.py tt grid`, `tt core`, `tt noc` and `tt memory`. See [PERF_TT.md](../docs/PERF_TT.md#closer-views-of-a-report).

## The kernel

Write `brisc`, `unpack`, `math` or `pack`: each runs on that RISC-V core, with nothing of TT-Metal in between.

```c
#include "tensix.h"
//@ x: f32[32] = -4 .. 4
//@ out y: f32[32]
void math(void) {
    lreg_from_l1(0, X);
    TTI_SFPMAD(0, 0, 10, 1, 0);
    TTI_SFPNOP();
    lreg_to_l1(1, Y);
}
```

A buffer `x` becomes the pointer `X` and the length `X_COUNT`. `tensix.h` is made from ttsim's instruction table, with every
instruction as `TTI_NAME(…)` (fixed operands) and `TT_NAME(…)` (built while running), highest bits first as in TT-Metal.
`lreg_from_l1` and `lreg_to_l1` move a vector register without setting up the unpackers. They are for trying things out: on a real
Wormhole, `lreg_to_l1` leaves packer 0 busy.
