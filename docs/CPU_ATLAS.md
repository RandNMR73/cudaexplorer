# CPU instruction atlas

Every ARM (A64), x86-64 and standard RISC-V instruction LLVM knows: its forms, its bits, what it reads and writes, how long it takes and where that number comes
from. It is three sets, `arm64`, `x86_64` and `riscv64`, in the [instruction atlas](../isa/FORMAT.md) that any hardware can join.

    python3 explorer.py                                   # http://127.0.0.1:8770/atlas/, or Instructions on the CPU page
    python3 explorer.py isa 'fmla v0.4s, v1.4s, v2.4s'    # the same in the terminal
    python3 explorer.py isa --help                        # searches, source lines, records, bit edits, --json

Click an instruction in the CPU explorer's listing, or in a source line, and its page opens. `/atlas/arm64/fmla` is always that instruction, and an address keeps the exact line, so it can be shared
or bookmarked. `/` searches, `J` and `K` go through the forms, the arrow keys move along the bits, Enter flips one and Back undoes it.

![One line of ARM: its forms, bits, registers and times](cpu-atlas.png)

## Where each thing comes from

| What | From | Checked against |
| --- | --- | --- |
| Forms, encodings, operands, flags | the installed LLVM's own instruction tables, read by `walk.cpp` | its assembler and disassembler, both ways |
| ARM field names | Arm's own where it splits the bits as LLVM does, else rules in `names.py`; the bits are found by changing an operand and seeing what moves | each bit set alone, and LLVM's operand read back |
| x86 parts (prefixes, opcode, ModRM, SIB, displacement, immediate) | `x86.py` | every form's parts add up to its bytes |
| Extension each x86 form needs | rules in `names.py`, by encoding and name | what clang asks for before it compiles the matching intrinsic, where there is one, and Intel XED's list. The page says when a form is in neither |
| Times **measured** | this chip, by `measure.py` | `perf/backends/cpu/costs`, made by other code |
| Times **modelled** | LLVM's tables for named chips. Nothing ran | `llvm-mca` |
| Source that becomes it, intrinsics | each one compiled with the installed clang; the instruction it became is what is listed | itself |
| Descriptions, nearest on the other side | written for this project (`describe.py`, `PAIRS` and `FAMILIES` in `atlas.py`) | nobody else yet: report a wrong one |

LLVM has one table for every Apple chip up to the M5. It was written for the A7 of 2013. It also lends one table to several other chips; the page
names the owner.

**x86 has no measured times.** This Mac would translate x86 code to ARM, so a stopwatch would time the translation.

A form is one entry of LLVM's tables. That is finer than a manual's in some places (each vector width is one) and coarser in others: `add x0, x1, x2`
and `add x0, x1, x2, lsl #4` are one form with different costs. Where that matters the atlas times both and gives each a name: `ADDXrs:plain` and `ADDXrs`.

**RISC-V** has its 1,311 standard 64-bit forms, vectors included, and times for the chips with vectors that LLVM has a table for. All of them are modelled:
nothing here runs RISC-V but an emulator, which has no cycles. A vector instruction's time hangs on how many registers it works on at once, so it is asked for twice,
at LMUL 1 and LMUL 8. SiFive's X280 starts one `vadd.vv` every 2 cycles at LMUL 1 and one every 16 at LMUL 8. The bits agree with
Tenstorrent's documentation of its own RISC-V cores for the instructions both have. Left out: instructions only one maker has, drafts, and extensions that give the
same bits a second meaning (Zfinx, Zcmp, Zcmt, Zilsd).

## How the times are made

- **Latency** is from one input to one output. Copies run in a row, each one's output feeding that input of the next. If an output can't feed
  the input directly, a second instruction joins them. When its own latency is known it is taken off. When it isn't, as when a value moves
  between the general and the vector registers, the page says **≤**: the true number is at most that.
- **One every** is throughput: copies that don't depend on each other. 0.25 means four start each cycle.
- **Micro-ops** comes from how much room a copy takes beside no-ops.
- Division and square root depend on the numbers, so they are timed with easy and with hard ones and shown as a range. The hard ones aren't
  proven to be the worst.
- Performance and efficiency cores are timed apart, by cycles counted for the thread, so clock speed doesn't matter.
- Each loop keeps the smallest of 7 samples, and only if at least four are within 4% of it. The whole run is done twice. A number that moved by more
  than 10% is timed a third time, and one that no two runs agree on is dropped and named.
- Some loops settle into one of two speeds, depending on how the core happens to schedule them. Their number reads `4 to 5.7`: the fastest seen,
  then the slower one. Everywhere else, and in searches, the fastest counts.
- Addresses hit the first cache. A miss costs more, and an instruction next to others may compete with them for a unit: `explorer.py why` measures
  your own code.

Not measured, each with its reason on the page: jumps, system calls and waits, `mrs`, pointer authentication (a wrong signature traps) and
store-exclusive (it needs its matching load).

To time another ARM Mac, run this on it. It writes `cpu/isa/data/timing/CHIP.json`, and every chip with a file is shown:

    python3 explorer.py isa --measure

It refuses to start while `perf/check.py cpu --grade` runs, and saves nothing if it disagrees with that chip's file in `perf/backends/cpu/costs`.
`python3 explorer.py isa --differs` lists where LLVM's table is far from the measurements.

## For agents

`perf/mcp.py` offers `instruction` and `find_instructions` over every set in the project. `python3 explorer.py isa --json --short` answers the same from a
shell, and prints a sentence on stderr with a nonzero exit when it can't. [isa/FORMAT.md](../isa/FORMAT.md) has every field.

## Building the data again

After Homebrew's `llvm` changes: `python3 cpu/isa/build.py`, then `python3 cpu/isa/riscv.py`. They write the three files in `cpu/isa/data` and stop if a field's bits don't read back.

### What Arm and Intel say

Both publish their instructions as open data, and the atlas lays it beside LLVM's. `cpu/isa/official.py` finds each LLVM form in it by the bits of its example.

| From | Matched | Kept |
| --- | --- | --- |
| Arm's A-profile specification, open-source edition 2026-12 (BSD) | 7,480 of 7,484 forms | Arm's name, the features it needs, and its fields: all of a word's bits by Arm's names, with those that say which instruction it is |
| Intel XED v2026.11.29 (Apache-2.0) | 20,493 of 20,576 forms | XED's name, the set it is in, what it does to each flag, and whether it needs privilege |

LLVM's forms, their count and the times stay as they are. XED showed that our rule had 81 forms under the wrong extension, or under none, and those now have the right one.
Arm's fields replace the names of LLVM's only where both split the bits alike. Forms neither has are AMD's 3DNow!, the masked bit-matrix ones and a few prefixes.
Neither file has descriptions or times.

To make both again (a 7 MB download, then deleted):

```bash
python3 cpu/isa/official.py --fetch
```

The addresses, versions and Arm's checksum are at the top of that file. When Arm's file changes it stops, so that its licence is read again. Notices: [THIRD_PARTY_NOTICES.md](../THIRD_PARTY_NOTICES.md).

### Adding a better source

A script that turns another source into this shape can put it in `cpu/isa/data/more/arm64-NAME.json` or `x86_64-NAME.json`, and it is laid over LLVM's when the atlas loads:

```json
{"arch": "arm64",
 "source": "what the page should call it, with its version and licence",
 "pages": {"fmla": {"say": "one sentence", "kind": "multiply and add", "detail": "more"}},
 "forms": {"FMLAv4f32": {"ext": ["neon"], "flags": [], "detail": "more",
                         "fields": [["Rd", [4, 3, 2, 1, 0]], ["imm7", [21, 20, 19, 18, 17, 16, 15], 3, 1]]}}}
```

Forms are named as LLVM names them (shown on each page). A field is its name, its bits from the highest, which of LLVM's operands it holds (counted from 0) and 1 if it is signed. Only the
keys above are taken. An added file can't remove a form or change a time.

## Files

| File | What it does |
| --- | --- |
| `cpu/isa/riscv.py`, `rvsay.py` | RISC-V: makes its data, and answers from it |
| `cpu/isa/book.py` | the three sets as the shared atlas asks for them, what a C file's lines become, and `--measure` |
| `cpu/isa/atlas.py` | loads the data, puts the two kinds of time side by side, and reads and writes lines through LLVM |
| `cpu/isa/build.py`, `walk.cpp`, `learn.py`, `names.py`, `describe.py`, `x86.py` | make the data |
| `cpu/isa/official.py` | Arm's and Intel's own data, into `cpu/isa/data/more/` |
| `cpu/isa/measure.py`, `bench.c` | make the times |
| `isa/` | search, the page, the terminal and the checker, for every set |
| `cpu/isa/tests/` | tests, about a minute: `python3 -m unittest cpu/isa/tests/test_isa.py`. The page's test needs Google Chrome and node, and is skipped without them |
