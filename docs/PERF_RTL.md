# Following a slow line into the hardware

When a hardware design's source is available, a run can be simulated exactly and every cycle looked at: the source line, its instructions, the
stage each one is in, and the signals that made it wait.

**The numbers are exact for that design in simulation. They are not measurements of a chip**: a chip's clock, memory and build would differ.

**NVIDIA's and Apple's designs aren't public, so their chips can't have this view.** Nothing here guesses at their insides. The same goes for
any other chip whose source isn't published.

![A load that misses the data cache on Vortex: the line, the instruction, its stages and the signals that made it wait](rtl-vortex-dark.jpg)

Needs [Verilator](https://verilator.org) 5 or later (`brew install verilator`) and a C++ compiler.

## Use it

    python3 explorer.py rtl list                       the designs, and what each still needs
    python3 explorer.py rtl run FILE                   simulate, say what limits it, keep the recording
    python3 explorer.py rtl longest last               the longest wait and its signals (--line N, --cause C)
    python3 explorer.py rtl rows last 100 220          pipeline rows, one character a cycle
    python3 explorer.py rtl signals last 100 220 'pc[c]' 'w_*'
    python3 explorer.py rtl vcd last 100 220 > run.vcd      for GTKWave or Surfer
    python3 explorer.py rtl open last                  the page

`--json` gives data. `python3 explorer.py why FILE` gives the usual [answer](PERF.md) for the same run, and agents have the tool `look`.

The page is at `/rtl/` in the explorer, and opens on a recorded run (`perf/backends/rtl/example`: `horner.tva` on the tiny core), so nothing has to be built to look around. Click a line or an instruction to go to its longest wait; click a wait to see its signals; click in the
signals to choose the instruction that waits there. **?** lists the keys. It loads only the cycles around what is on screen: in
a run of 746,000 cycles a jump to any place took about 0.1 seconds or less, after one first reading of 4 seconds.

The signals are drawn by the page itself. The open-source waveform components we looked at are whole applications (Surfer, vcdrom, Konata) or need
other libraries (d3-wave, WaveDrom), and none shares its cycle axis with a pipeline chart. `rtl vcd` gives a file for those.

## The designs

| | |
| --- | --- |
| `tiny` | a vector accelerator written for this tool: 2 cores of 8 lanes, scratchpads, DMA, one shared memory. Programs are `.tva` files; examples are in `perf/backends/rtl/planted` |
| `vortex` | [Vortex](https://github.com/vortexgpgpu/vortex) (Apache-2.0), an open-source RISC-V GPU: 1 core, 4 warps of 4 threads. Get it once with `python3 explorer.py rtl setup vortex` |
| `abacus` | a small matrix accelerator to change: a grid of int8 multipliers, a scratchpad in banks, one data mover. Programs are `.matmul` files; [the chip designer](CHIP.md) has its own page |

Vortex's kernels are ordinary C++ with [`kernel.h`](../perf/backends/rtl/designs/vortex/kernel.h); examples are in `designs/vortex/kernels`.
Run them with `--target vortex` (`why` also needs `--on rtl`). They are compiled with an ordinary clang that has a RISC-V target (Homebrew's
`llvm`), so Vortex's own toolchain isn't needed. What that costs: its compiler puts a split and a join around an `if` that threads of one warp
answer differently, and here the kernel says so with `IF_LANES(...)`. Each result is checked against the same file run on this computer.

## How the time is counted

Each cycle, each unit that starts instructions either started one, which is work, or did not. If it did not, the description's rules are tried in
order and the first that holds names the wait. If none holds, the cycle is `unexplained`; it is never shared out.

Where several units (a GPU's warps) share one issue slot, an empty cycle of the slot is charged to what the next one to start was waiting for in
that cycle. So a warp left to work alone shows its own waits as the cause, not `imbalance`; a caveat then says how many warps had work.

## Every form it takes

    python3 explorer.py rtl forms tiny                       the design: its Verilog, Verilator's tree after each pass, and the C++ it writes
    python3 explorer.py rtl forms FILE --target vortex       a program: source, compiler forms, instructions, and the signals each one drove
    python3 explorer.py rtl forms tiny --form tree-990-final      one form alone, whole

`--json` gives a document in [the shared format](../lower/FORMAT.md), with links by the source locations the tools keep; `lower(ask)` in `backend.py`
gives the same to a page. Trees are large (90 MB for the tiny design), so a document has the forms asked for with `--form` or `--all`, or else a
selection, and names every other in `missing` with its id. When a form in between is left out, `from` names the nearest one before it.

Trees and C++ come from a second run of Verilator with the same settings as the simulator, so they are marked `rebuilt`. The C++ is a program that
imitates the design; a chip is made from gates, which need Yosys. This view doesn't run it, and `missing` says so.

For Vortex the trees pass 100 MB each once the design is flattened, and 500 MB later. They are written out up to that point (38 passes), and each
later pass is named without its tree. Vortex's first document takes 2 to 5 minutes and the tiny design's 10 seconds; after that, about a second.

## A testbench's run

[The chip design suite](CHIP_SUITE.md) opens the run of an ordinary testbench here. It has every signal by cycle and what the testbench reported, but no reasons for waits: nobody has said
what that design's signals mean. **Simulate** can't repeat such a run from here, and says so; run it again in the suite. `python3 explorer.py rtl signals last 10 40` works on it as on any other.

## Change a design and compare

    python3 explorer.py rtl compare FILE tiny tiny+MEM_LATENCY=100
    python3 explorer.py rtl compare FILE /path/to/a/design /path/to/a/design+N=8,LATENCY=2

A target can be the path of any folder with a `design.py`, and `+NAME=VALUE` gives its parameters other values; each version is built once.
`compare` refuses versions that don't compute the same answer. `explain.compare(path, targets)` is the same as a call.

## Add a design

Make `perf/backends/rtl/designs/NAME/design.py`. Copy [the tiny one](../perf/backends/rtl/designs/tiny/design.py). `python3 explorer.py rtl list`
then says everything that is wrong or missing in it, before anything is built; a signal the hardware doesn't have is named on the first run.

| Field | |
| --- | --- |
| `TITLE`, `ABOUT` | what it is |
| `SOURCE` | `files` in this folder, `licence`, and for someone else's design `fetch`: `url`, `commit`, `paths`. Only `rtl setup` downloads |
| `TOP`, `CLOCK`, `RESET`, `DONE` | the top module and three of its ports. `RESET_LOW`, `RESET_CYCLES`, `DRAIN_CYCLES` (cycles to run on after the end) and `MAX_CYCLES` are optional |
| `READABLE` | modules whose signals may be read |
| `VERILATOR`, `TARGETS` | flags for Verilator, and `{id: {name, flags}}`. `{src}` is the fetched source, `{here}` this folder |
| `CLOCK_HZ` | only to draw a run in seconds |
| `INDEX` | letters for copies, `{"c": 2}`: then `pc[c]` stands for `pc[0]` and `pc[1]` |
| `SIGNALS`, `WINDOW` | short name to path, `"pc[c]": "tiny.cores[{c}].core.pc"`. Those in `WINDOW` are kept only for the first 20,000 cycles; put wide ones there |
| `ISSUE` | what starts instructions: `unit`, `kind`, `slot` and `parent`; `alive`, `fires`, `pc`, `tag` as expressions; optional `valid` (when `pc` and `tag` hold), `lanes` with `active`; and the rules `work`, `waits`, `idle` |
| `STAGES` | in order, `{name, at, tag, pc}`: the instruction `tag` enters the stage when `at` is true. The last has `end: True` |
| `PARTS`, `MOVES`, `LIMITS` | optional: other units and when they are busy (`waits`, rules as below, say what each waited for when it wasn't), bytes moved, and the least cycles the work could take |
| `PARAMS` | optional: the top module's parameters that may be changed, `{"N": {default, about, values}}`. `configure(settings)` returns the fields that change with them, such as `INDEX`; `SET` in the module holds the values in use |
| `ROW` | optional: what one line of work is called, if not an instruction |
| `LANGUAGE`, `ASSEMBLY` | optional: how to colour the source and the instructions |
| `ADVICE`, `NOTES` | optional: what to try for each cause, and what to keep in mind |

A rule is `{when, cause, detail, signals}`: an expression, one of the [shared causes](../perf/FORMAT.md), the design's own words, and the signals
that show it. `by` is the tag of the instruction waited for. Expressions use signal names, numbers, `and or not`, comparisons, arithmetic,
`bit(x, i)`, `bits(x, high, low)` and `ones(x)`.

One function is needed: `load(path, function, inputs, threads)` returns `memories` (path to words or bytes), `rows` (`{pc, line, text}`),
`function` and `inputs`. Write `check(loaded, dumps)` too: it compares the memories named in `load`'s `check` with a reference, and a
design whose answers are wrong says nothing about speed. `answer` lets a faster version be compared; `prepare(root)` runs once after a fetch.
`counted(loaded, dumps)` is optional: units whose busy cycles the hardware counted itself, `{unit, kind, parent, cycles}`, such as each multiplier of a grid.

**It need not be a processor.** `pc` is any number that says which entry of `rows` this is, such as a command's place in a list, and `tag` tells two
of them apart. [`tests/grid`](../perf/backends/rtl/tests/grid/design.py) is a multiply-accumulate grid with a list of commands and no program counter.

`forms(path, function)` is optional: the forms a compiler takes a program through ([Vortex's](../perf/backends/rtl/designs/vortex/compiler.py)).

A design with a memory port needs a small top module with the memory inside, as Vortex has. It is also the place to give plain names to signals deep
inside: [`top.sv`](../perf/backends/rtl/designs/vortex/top.sv).

## Checks

    python3 perf/backends/rtl/tests/test_rtl.py        about a minute, no network, only the two small designs
    python3 perf/backends/rtl/tests/fuzz.py 600 1      random programs against a plain model of the tiny design
    python3 perf/check.py rtl --grade                  the planted programs
    python3 perf/backends/rtl/tests/vortex.py          Vortex's kernels, once it is set up

The grade covers the tiny design only. Vortex's kernels are checked for right results, for cycles without a reason, and for whether four rewritten
versions that do as much work are faster. They are, but only 1 of the 4 landed in the range the advice predicted, so on Vortex take those ranges as
rough guesses. No held-out set was made for it.

Everything is in `~/.cache/kernel-explorer/rtl` (or `$KERNEL_EXPLORER_HOME/rtl`): source, simulators, and the 12 newest recordings.
