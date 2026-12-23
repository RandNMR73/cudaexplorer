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
| Matches the docs | every documented mode gave the documented result, on random inputs | 16 | 14 |
| Partly there | right where it runs, but ttsim refuses some documented modes or operands | 20 | 26 |
| Not in ttsim | the run stops at it | 36 | 40 |
| Not compared | only its encoding, ttsim's source and the issue tracker were read | 56 | 57 |

Versions: ttsim v1.19.0 (`9460479`), tt-isa-documentation `8c71bed`.

### What was compared

The Vector Unit. `audit/compare.py` takes the pseudocode from Tenstorrent's documentation as it stands, compiles it into one program
with ttsim's own `tensix.cpp`, and runs both on the same registers, flags and configuration: about 124,000 cases on Wormhole and
149,000 on Blackhole, 32 lanes each. No result differed. To show that the comparison can fail, five errors can be planted in the
docs' side, and a test expects them to be found.

The Matrix Unit, the unpackers, the packers and the Scalar Unit were **not** compared. Instructions such as `ELWADD`, `MVMUL`,
`UNPACR` and `PACR` say "Not compared" in the listing. Where ttsim's authors note in their source that something isn't modelled,
the note is shown with its line.

### The bugs ttsim hides

The worst case is code that works in ttsim and not on the chip. `SFPMAD` and its relatives take two cycles. ttsim writes the
result at once. A Wormhole chip lets the next Vector Unit instruction read the old value, and Blackhole waits except for a few reads
its interlock misses. `hazards.py` holds those rules, from "Instruction scheduling" in the docs' `SFPMAD.md`, and marks the line.
See `examples/early_read.c`.

What it can't see: an instruction built while running (`TT_…` rather than `TTI_…`), which the page lists as not checked, and a
pair split by a jump, a label or a call. Other ordering rules between units aren't checked.

### Doing it again

    python3 explorer.py tt --audit      # about a minute, rewrites audit/audit.json

Add what you read on ttsim's issue tracker to `audit/known.json`. For another version of ttsim or the docs, change the pins at the
top of `ttcore.py`, delete nothing, and run `tt-setup` and the audit again. A test fails when the audit and the pins disagree.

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
