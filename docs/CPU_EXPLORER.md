# CPU explorer

One kernel, built for ARM, x86 and RISC-V, with its assembly beside the source, on an Apple silicon Mac.

    python3 explorer.py                 # http://127.0.0.1:8770/cpu/
    python3 explorer.py open saxpy.c    # your own file: .c, .cpp or .py
    python3 explorer.py bench saxpy.c   # the same as text; --metric prints METRIC lines for an experiment log
    python3 explorer.py across saxpy.c  # over 35 chips at once; --run checks each result

Everything runs on your computer. No source is sent anywhere.

Click an instruction in the listing for its page in the [instruction atlas](CPU_ATLAS.md): forms, bits, and measured and modelled times.

## Where each number comes from

| Label | Meaning |
| --- | --- |
| Measured | counted by this Mac while the ARM build ran on it (`proc_pid_rusage`: cycles, instructions, time on a core) |
| Translated by Rosetta 2 | counted while Rosetta 2 ran the x86 build. These are this Mac's ARM cycles, **not an x86 chip's** |
| Simulated | an emulator, Bochs or QEMU, ran the build. It shows that the result is right and how many instructions ran, **never how fast** |
| Modelled | computed by llvm-mca from LLVM's table for a named chip, without running anything |

llvm-mca assumes every load hits the first cache and every branch is predicted. LLVM has no table of its own for Apple's cores
and uses the 2013 A7's, and for Zen 5 it uses Zen 4's. The page says so where you choose them, and [Many chips](#many-chips) has the whole list.

A run takes 21 samples on a performance core and shows the middle one. When the Mac is busy, a note says how much. Cycles are the
number to compare, since time and clock speed move with the load.

## Many chips

The **Across chips** tab and `explorer.py across` build one kernel for every chip in `cpu/processors`: AMD Zen 1 to 6, twelve Intel cores, Neoverse N1 to V3, Grace, AmpereOne,
A64FX, and six RISC-V cores. For each they show:

- **cycles an element**, modelled by llvm-mca for the main loop: the cycles of one pass, over the elements one pass does. The elements come from what the
  compiler said when it vectorized or unrolled the loop. Where an emulator counts the instructions, that count checks it
- **whose timing table** the number comes from
- the **vectors** the compiler really used, which can be shorter than the chip's: Clang uses 256 bits on Intel's AVX-512 chips unless told
  `-mprefer-vector-width=512`. Those chips have a second row built that way, modelled without any drop in clock speed
- with `--run`, or Check results on the page, whether the **result** is right

```
python3 explorer.py across saxpy.c --chip amd --chip granite-rapids --run
python3 explorer.py across saxpy.c --json
python3 explorer.py across --list                   # every chip, its table, and where it runs here
```

Under each listing's target menu are the same chips. Choose a RISC-V one on the right side. Compiler steps works for all of them, and
instructions of all three architectures lead to the instruction atlas.

### Whose table

llvm-mca answers for nearly every chip name, often with another chip's table. For LLVM 23.1.8:

| Chip | Table |
| --- | --- |
| Zen 1, 2, 3, 4 | their own |
| Zen 5, Zen 6 | **Zen 4's** |
| Haswell, Skylake, Skylake-X, Ice Lake, Alder Lake P, Sapphire Rapids | their own |
| Lunar Lake | its own, but **doubtful**: it keeps a load port busy for 7 cycles a load, so loops that load look several times too slow |
| Granite Rapids, Diamond Rapids | **Sapphire Rapids'** |
| Arrow Lake, Arrow Lake S, Clearwater Forest | **Alder Lake P's**. Clearwater Forest has efficiency cores, so for it this is a different kind of core altogether |
| Neoverse N1, N2, N3, V1, V2, V3, A64FX, `ampere1`, `ampere1b` | their own; Grace is a Neoverse V2 |
| `ampere1a` | **`ampere1`'s** |
| SiFive P670, P870-D, X280, SpacemiT X60, Ascalon-X | their own, or their series' |
| Veyron V1 | none, so it isn't modelled |

This is read out of the installed LLVM library, not from its documentation: `cpu/processors/tables.py` compares the address of the table each name leads to.

### How a result is checked

The build runs on made-up inputs, and the same source runs on this Mac's own core with the same inputs. Whole numbers must match bit for bit. Floating-point numbers may differ
within the source's `//@ tolerance` (1e-5 unless it says), because they legitimately can: a chip with a fused multiply-add rounds once where another
rounds twice, and `-ffast-math` lets the compiler add in another order for each vector length. The largest difference is always shown.

### Inside fourteen cores

These files in `chips/` hold the parts of each core and its caches and TLBs, in the formats of `core/FORMAT.md` and `cache/FORMAT.md`: `zen3`, `zen4`, `zen5`, `golden-cove`,
`sapphire-rapids`, `granite-rapids`, `lion-cove`, `skymont`, `neoverse-n1`, `neoverse-n2`, `neoverse-v1`, `neoverse-v2`, `neoverse-v3` and `cortex-x925`. Each also says what its
branch predictor can remember, which pairs of instructions join, when a load gets its value from a waiting store, what the prefetchers follow, what a line passed between
cores costs, and which code is slow though it is right.
`python3 explorer.py cache --chip zen4` prints the memory levels, and with a file it sends the program's call through them.
Nothing in these files was measured here: every number is somebody else's and says whose, and where two disagree the other one stays beside it. What nobody
publishes, such as the largest number of rounds of a loop that Golden Cove can predict, is marked unknown and says who was read.

- **Zen 5** is the server and desktop core, which works on 512 bits at once. Notes say where the laptop version differs.
- **Granite Rapids**: many numbers were measured on Meteor Lake, a laptop chip with the same Redwood Cove core, and each says so beside the number, on the page and in the commands. Numbers from a page about the core and no chip say `the core in general`. The cost of a wrong guess is Sapphire Rapids'.
- LLVM has no table for either, so their costs come from measurements others published, and cycles from `llvm-mca` are Zen 4's and Sapphire Rapids'.
- Where a core has several schedulers, each is a part of its own. How the chip chooses among them isn't published: a model has to pick a rule.

`chips/apple_m1.json`, `apple_m2.json` and `apple_m4.json` hold Apple's other chips in the same way, with both kinds of core. The compiler has no model of them, so nothing here simulates code for them.
The M1 is known best; of the M2 and M4 no page that can be read gives latencies, and of their efficiency cores little but the caches. The M4's matrix unit (SME) is among its facts.

`python3 chips/sources.py zen5` fetches the pages a file names and lists the numbers it can't find on them. It needs the network and saves nothing.

## How code for other chips runs here

| Code | Runs in | Notes |
| --- | --- | --- |
| x86 up to AVX2 | **Rosetta 2** | already on the Mac |
| AVX-512, and AVX2's newer additions | **Bochs** 3.1 (`brew install bochs`) | as its Sapphire Rapids or Arrow Lake model. It has none of AMD's newer chips, so before a Zen 4 or 5 build runs there, every instruction set it uses is looked up in the atlas and compared with what Bochs says the model has. One it lacks is refused by name |
| ARM with SVE and SVE2 | **QEMU** (`brew install qemu`) | as Neoverse N1, N2, V1 and A64FX. For the others, as a processor with every ARM extension and 128-bit vectors, which can't notice an instruction the real chip lacks |
| RISC-V with vectors | **QEMU** | set up with each chip's vector length and extensions. Needs an ELF linker: Rust's `rust-lld` or Homebrew's `lld` |

There is no operating system inside the emulators, only the few instructions in `cpu/bare` that start the machine. So a kernel there can't call a system library:
`memcpy`, `memset` and `sqrt` are provided, and C++ headers such as `<algorithm>` and `<cmath>` can be included. A call to anything else, such as `sinf` or `malloc`, is refused by name. The object file is the listing's own. A run takes a second or two,
and buffers over 256 KB of results are cut down to a smaller n, which the answer says. AMX, SME and AVX10.2 aren't covered.

Not used: QEMU's user mode runs only on Linux and BSD, Compiler Explorer's public API sends your source to someone else, Blink's vector support is too small, and v86 is 32-bit.

## Any function

Any C or C++ function works as it stands, `static` and namespaced ones too:

    python3 explorer.py bench image.cpp:blur       # and cycles, memory, across, lower
    python3 explorer.py bench image.cpp            # the only function, or the one called kernel

On the page, a list above the source has the file's functions. What the function needs is made up from its types: numbers that look like a size get `n`, structs and
pointers inside them are filled, and a buffer gets the length that one watched call on this Mac touches. `n` is 4,096, or less where the data would pass 48 KB, which is what `why` uses too for most functions. **The first line of every result says what was made up.** When that includes the size, it also says how
to choose one, and the first `n` whose data no longer fits each cache of the chip, if `chips/` has that chip. That comes from the bytes the call is given at three small sizes. A `//@` line
sets any of it by name, as below. A result, and everything the function wrote, is what gets compared: with `reference`, if there is one that takes the same, with the other side, and with an
emulator's run.

- Each timed sample starts from the same data. The calls inside one sample go on from what the last call left, so time a function that sorts its input with that in mind.
- With two sizes, such as a width and a height, both get `n`, and "an element" means one `n`. With none, the numbers are for a whole call.
- Not covered: a function given another function, class members, templates that nothing uses, and numbers over 64 bits. Each is refused with what to do instead.

This is shared with the Raspberry Pi and microcontroller page: `calls/callplan.py` reads the types and writes the call, and `cpu/anyfn.py` fits it to this page.

## A kernel

With a function called `kernel` that takes `n`, numbers and pointers to numbers, nothing is guessed. `//@` lines say the rest:

```c
//@ n = 4096
//@ a = 2.5
//@ A = n*n          (a buffer's length, n unless you say)
//@ flops = 2*n      (adds the floating-point rates)
void kernel(size_t n, float a, const float *restrict x, float *restrict y) { … }
void reference(…)    // optional: the output is checked against it
```

Kernels run in a macOS sandbox: no network, no reading under `/Users`, and writing only to a temporary folder.

### Python

```python
#@ n = 4096
#@ a = 2.5
#@ x: f32[n]
#@ out y: f32[n]
def kernel(n, a, x, y): ...
```

Buffers arrive as `array.array`, filled with the same numbers as in C. The listing is the interpreter's bytecode. After a run,
**Interpreter** shows how often each instruction ran and which faster form Python (3.11 or later) rewrote it into. Garbage
collection is off while timing, as in `timeit`.

The x86 side needs a Python that has an x86 half, such as python.org's or Apple's; Homebrew's is ARM only. The explorer starts
with one Python that has both, so the two sides differ only in the processor. A NumPy built for ARM only can't load there, and the
page says so. Pythons under your home folder are left out, because the sandbox can't read them.

**Processor instructions**, above a listing, shows what the processor ran under each bytecode instruction. Python makes no machine code
from your source: these are the interpreter's own instructions, and those of the C functions it calls, NumPy's included. They are
recorded one at a time (`cpu/pystep.c`) during one call at n = 32 or less, after 200 calls that let Python settle on its faster forms. So
they are what ran, and not a speed. The same as text, with `--brief` for the counts alone:

    python3 explorer.py asm saxpy.py --python 3.14
    python3 explorer.py asm saxpy.py --x86          # as x86, before Rosetta 2 translates it

The recorder finds each bytecode instruction by itself, then compares every count with Python's own. If one differs, the page says so.
When C code calls back into Python (a `key=` function, a generator), the C instructions after the callback returns are listed under
the callback's last instruction. macOS doesn't allow recording in Apple's own Python on ARM.

There is no pipeline model for Python: the loop runs inside the interpreter or NumPy, not in code made from your source.

## Close up

**Cycle by cycle** shows what each instruction of a loop waited for, and what limits the loop (modelled). For Zen 4, Zen 5, Sapphire Rapids, Granite Rapids and Neoverse V2 it draws the core below the schedule, without the program in it. For an Apple M3 it draws the inside of the core with the program in it, from the front end to retirement: what is known of each part and how, where every slot of every
cycle went, how full each queue was, and one instruction's whole life ([CORE.md](CORE.md)). **Memory map** records every load and
store of one call: its steps, the lines it shares and how soon it comes back to them (measured). Both are also commands: [CPU_DEEP.md](CPU_DEEP.md). **Cache levels** runs that call through this chip's caches, or another's: [CACHES.md](CACHES.md).

## Compiler steps

**Compiler steps**, above each listing, shows every form the source takes on the way to the processor. The list on the left names them all.
Choose one to read it alone, at full width, or put another beside it: pointing at a line lights up what it became there. Under a form are the
compiler's passes. Choose one to see what it changed, or the whole function as it stood then, and step through them with ← and →.

| Made by | Forms |
| --- | --- |
| Clang, Apple Clang | source, preprocessed source, syntax tree, LLVM IR before optimization, LLVM IR optimized (with its passes), LLVM IR ready for the target (Clang only), machine IR first and final (with its passes), assembly, machine code |
| GCC (ARM only) | source, preprocessed source, GCC's syntax tree, GIMPLE first and optimized (with its passes), RTL first and final (with its passes), assembly, machine code |
| Python | source, syntax tree, bytecode, specialized bytecode (3.11 or later), the processor instructions that ran |

Each form says how far to trust it:

| Label | Meaning |
| --- | --- |
| Emitted | the compiler wrote it in the same build that made the final code |
| Rebuilt | the compiler wrote it in a separate build with the same settings |
| Decoded | read back from the final code |
| Recorded | seen while the program ran |
| Matched | worked out by comparing, so not certain. Mostly used for lines, not forms |

The build that writes the steps is compared with one that doesn't, byte for byte. If they ever differ, the forms say Rebuilt.

What can't be shown is in the list too, greyed, with its reason: a processor's micro-operations, which the makers don't publish; the ARM
code Rosetta 2 makes from an x86 build, which Apple documents no way to see; Apple Clang's last changes to the IR; GCC's passes over the
whole program; and, for Python, machine code made from your source, because Python makes none.

The address holds the choice, so it can be shared or opened. In ⌘K, type a form's name, such as "Show LLVM IR". The same as text:

    python3 explorer.py lower saxpy.c                                  # the forms
    python3 explorer.py lower saxpy.c --list                           # and every pass, numbered
    python3 explorer.py lower saxpy.c --form ir-opt                    # one form
    python3 explorer.py lower saxpy.c --form ir-opt --pass 28          # the function after that pass
    python3 explorer.py lower saxpy.c --form ir-opt --pass 28 --diff   # what it changed
    python3 explorer.py lower saxpy.c --target x86-v3 --compiler apple-clang --flags "-O2" --json
    python3 explorer.py open saxpy.c --form ir-opt --pass 28           # the page, there

Agents have the same in the `forms` tool ([PERF.md](PERF.md)). [lower/ADDING.md](../lower/ADDING.md) says how to add other hardware.

## Files

| File | What it does |
| --- | --- |
| `cpu/core.py`, `cpu/harness.h` | compile, read the assembly, model, run (C and C++) |
| `cpu/pycore.py`, `cpu/pyharness.py` | the same questions for Python |
| `cpu/pystep.c` | records every processor instruction of one call |
| `cpu/lower.py` | every form a kernel takes, as a document (`lower/FORMAT.md`) |
| `lower/cli.py`, `lower/web` | the `lower` command and the Compiler steps view, for any hardware |
| `cpu/processors`, `cpu/catalog.py` | the chips as data, and how to add one ([ADDING.md](../cpu/processors/ADDING.md)) |
| `cpu/across.py`, `cpu/web/across.js` | one kernel over many chips |
| `cpu/emulate.py`, `cpu/bare` | runs a build in Bochs or QEMU and compares its result |
| `cpu/anyfn.py`, `calls/` | calls any function, with inputs made up and said |
| `cpu/server.py`, `cpu/cli.py` | the local server and the command line |
| `cpu/web/shell.js`, `shell.css` | what the CPU and Tenstorrent pages share |
| `explorer_tests/test_explorers.py` | tests, about a minute: `python3 -m unittest explorer_tests/test_explorers.py` |
| `explorer_tests/test_chips.py` | tests of the chips and emulators, about a minute |
| `explorer_tests/test_any_function.py` | tests of functions of any name and type |
| `explorer_tests/test_lower.py`, `lower/tests` | tests of the compiler steps, about half a minute |

The server listens on 127.0.0.1 only and takes a call only with the key in its own page.
