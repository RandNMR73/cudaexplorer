# Adding a board

One file, `embedded/boards/ID.json`, and no code. Copy the board with the most similar core, change it, then:

    python3 explorer.py embedded check                                     # names every mistake
    python3 explorer.py embedded embedded/examples/divide.c --board ID     # builds, times and runs it
    python3 explorer.py embedded chips                                     # writes the shared copy in chips/

## What is in it

`id`, `name`, `maker`, `kind`, `page`, `units`, `facts` and `curves` follow the shared format for facts about chips. Each fact has a `unit`, `name`,
`value`, `unit_of`, `kind` (`measured`, `documented`, `modelled` or `unknown`), `source` and `note`. **Every fact needs a source you have opened.** What you can't
source is `null` with the kind `unknown` and a note that says why. These are used by name: `core clock`, `ram size`, `flash size`, and the ones `code.fetch` names.

| Key | What it is |
| --- | --- |
| `core` | the name `clang -mcpu=` takes. `embedded/cores/CORE.json` must exist: see below |
| `memory`, `start`, `notes` | the board's own memory levels: only what differs from or adds to its core's file, matched by `id` and then field by field. `start` names each way in |
| `fpu` | `none`, `single` or `double` |
| `simd` | `true` when the compiler can vectorize for it |
| `build` | `arch` (`arm64`, `thumb` or `riscv32`), `triple`, `flags` for the core, and `opt`, the usual optimization |
| `timing` | `by` `llvm-mca` with `cpu`, the `table` LLVM really uses, and `own`: `false` when it is another core's. Or `by` `documented` with a `table` in `embedded/timing/`. `warn` is said beside each time. `low` lists instructions the table makes too cheap, with the maker's time, which then goes into the time shown first; `null` makes it "at least" |
| `code` | `runs` from `flash`, `ram` or `memory`; the sections that are the exception; and `fetch`: bytes a read, the name of the flash fact with its cost, and the unit of the cache in front, or `null` |
| `emulator` | `null`, or QEMU's `program`, `machine`, `cpu`, where to put code and data, how much `room` there is for data, `exact` (is it this board?) and `says`, which tells a person what it really is |
| `recording` | how a real board is recorded: `linux-perf` or `cycles.h` |

## The inside of a core

`embedded/cores/CORE.json` is shared by every board with that core. `cores`, `pipeline` and `work` are the parts from fetch to finish and the cost of each kind of instruction, in the shared format `core/FORMAT.md`;
`memory` holds the caches and address tables that belong to the core, in `cache/FORMAT.md`; `notes` are plain sentences for a person. A number nobody publishes is `null` with the kind `unknown` and a `note` that
says where you looked. When sources disagree, put the maker's first and the rest in `others`. Never average them. A number from a forum or the press gets `by` and `"weak": true`. For a core that starts instructions in order, say `"order": "in"` in `cores`, name the two sides of each pair case, and give the shortcuts between classes as `feeds`: [core/FORMAT.md](../core/FORMAT.md) has the fields.

## Finding the table LLVM really uses

`llvm-mca -mcpu=` accepts many cores and quietly uses another one's table. Look the core up in LLVM's `ARMProcessors.td`, `AArch64Processors.td` or
`RISCVProcessors.td` at your version's tag, see which model it names, and check that both names give the same output. Then try a divide in a loop: tables for small cores often make it too cheap.

## A core with no table

Write `embedded/timing/NAME.json` from the maker's manual: `rules`, tried in order, each with `op` and maybe `args` (regular expressions), `cycles`, and `taken` or `most` when it varies.
An instruction without a rule means no time at all for that loop, so nothing is guessed.
