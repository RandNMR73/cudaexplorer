# Cycle by cycle, and the memory map

Two close-up views of one kernel on the CPU page, and as text or JSON for scripts and agents. They answer different questions, and they are
trusted differently: the first is a model, the second is counted.

    python3 explorer.py cycles FILE[:FUNCTION]                # why is this loop as slow as it is, instruction by instruction?
    python3 explorer.py cycles FILE --line 14 --turns 6       # the loop with line 14 in it, six turns
    python3 explorer.py cycles FILE --run                     # with the real run's cycles a turn beside the model's
    python3 explorer.py cycles FILE --cpu apple_m3:e          # on an efficiency core
    python3 explorer.py cycles FILE --cpu neoverse-v2         # another chip, by llvm-mca (also --target x86-v3 --cpu znver4)
    python3 explorer.py memory FILE[:FUNCTION]                # what does it touch, in what order, and does it come back in time?
    python3 explorer.py memory FILE -n 100000 --warm          # another size; a second call, after the first has filled the caches
    python3 explorer.py memory FILE --first 5000 --count 50   # fifty accesses, one by one
    … --json                                                  # everything either view knows

`FUNCTION` is `kernel` unless you name another. Any function works in `cycles`. In `memory`, and with `--run`, it must take numbers and pointers
to numbers; the first whole number it takes is the size, and the `//@` lines set the rest as they do for a kernel ([CPU_EXPLORER.md](CPU_EXPLORER.md)).

On the page they are the tabs Cycle by cycle and Memory map (keys 7 and 8); the one after them runs the same accesses through the chip's caches ([CACHES.md](CACHES.md)). Clicking a row goes to its line in the source and its place in the listing. Pointing at a
source line marks its rows.

## Cycle by cycle: modelled

**Two models, and each view names the one it used.**

| Chip | Model | |
| --- | --- | --- |
| Apple M3, either core | `core/model.py`: every queue, scheduler and unit with its measured size | the default on an M3. The page draws the core itself: [CORE.md](CORE.md) |
| other chips | llvm-mca with LLVM's table | times, and no picture of the core |
| `--cpu measured-costs` | `cpu/cycles.py`: this Mac's measured costs in a simple core without schedulers | the only one until now, and still what an Apple chip nobody has taken apart gets |

A loop can have two steady states: a counter in memory, in a loop shorter than the core is wide, runs at either speed, and which one a run gets isn't predicted. Both times are shown.

The rest of this section is about the last two. How far the first can be trusted is in [CORE.md](CORE.md).

One row an instruction, one column a cycle, for a few turns of the chosen loop.

| Mark | Meaning |
| --- | --- |
| outlined | it has come in and waits for data: the row says which register, from which instruction, of which turn |
| striped | its data is there, but every unit of its kind is busy |
| solid | it runs. Strong on the longest chain, faint elsewhere |
| a thin line | it is done and waits to leave in order |

**The least a turn could take** gives each limit alone: the front end, each kind of unit, and the longest chain from one turn to the next. The
largest is what the loop can't go below. **Where a settled turn goes** walks back from the last result, always to the thing that held it up, so
its parts add up to the turn.

Nothing watched the core. `--cpu measured-costs` works its schedule out in `cpu/cycles.py`: a small out-of-order core with this chip's own costs.

| What | Kind | Where from |
| --- | --- | --- |
| latencies, how many of each kind go at once, instructions a cycle | measured | `calibrate.c`, kept in `cpu/costs/`. The CPU profiler's own file is used when it is there |
| 630 instructions in flight; 2 multiply units; 2 branch units; one taken branch a cycle; what a shifted operand costs | assumed | the CPU profiler uses the same. Apple publishes none of them and nothing here measured them |
| every load hits the first cache, every branch is guessed right | assumed | look at the memory map to see whether the first is true |
| other chips | modelled | llvm-mca with LLVM's table. It gives times but no reasons: which result was waited for is worked out from the registers |

A measured rate close to a whole number is drawn as that many units, and the label keeps the rate: 3 load units (2.87 a cycle measured).

A load waits for an earlier store when the two addresses must be the same place, also when they are written differently (`[x8, #-8]` after
`str …, [x8], #8`). Two pointers that happen to meet aren't seen. The memory map does see them.

**Measure it too** (`--run`) runs the whole call here and divides its cycles by the turns the loop took, which are counted. Everything
outside the loop is in that number, so trust it for a loop that is most of the call.

### How far to trust it

Whole calls measured on an Apple M3 with `--run`, the steadiest of three, against `--cpu measured-costs`:

| Loop | Modelled | Measured | |
| --- | --- | --- | --- |
| four `fmul` in a chain | 16.00 | 15.89 | |
| eight `fdiv` | 8.00 | 8.02 | |
| 36 instructions with nothing to wait for | 4.00 | 4.01 | |
| a load beside the last store | 1.00 | 1.01 | |
| `cpu/examples/dot.c` | 42.50 | 42.87 | sixteen `fadd` in a chain |
| `cpu/examples/int8_dot.c` | 3.00 | 2.83 | |
| `cpu/examples/saxpy.c` | 2.67 | 3.11 | the model is too fast |
| `cpu/examples/gemm.c` | 2.67 | 4.27 | four turns at a time, so the loops around it are in the measured number |
| a counter in memory, always the same place | 6.25 | **3.95** | see below |
| each element from the one before it in memory | 6.25 | 6.97 | |
| a lone `casal` | 7.00 | **4.58** | its cost comes from a run with four threads |
| `ldr`, `lsr`, `add`, `casal` of one place | 15.25 | **9.04** | |

The hand-over from a store to a load of the same place isn't one cost on an M3. The same `ldr`, `add`, `str`, measured:

| In one turn | Modelled | Measured |
| --- | --- | --- |
| one | 6.25 | 3.91 to 3.95 |
| one, and eight `add` that have nothing to do with it | 6.25 | **1.34**, as fast as its instructions can come in |
| two | 12.50 | 12.01 |
| four | 25.01 | 24.70 |
| eight, as in `calibrate.c` | 50.01 | 50.06 |

So the core can hand a value over without the wait, at times. It depends on whether both are renamed in one cycle:
[CORE.md](CORE.md#a-stored-value-read-back) has the rule, found later, and a view that uses it. This view doesn't. For such a loop the view gives a range: from no wait at all to
the model's figure and 12% more, the furthest one was measured above it. The schedule is drawn with the wait.

The view says so on every loop with a hand-over or a locked operation. Zeroing or copying a whole vector register takes no unit: sixteen a turn
took 2.0 cycles where sixteen `fadd` took 4.0. The CPU profiler's own model still gives them one.

## The memory map: measured

The compiler's own assembly gets one call added before each load and store, with the address that instruction is about to use. So these are the
real instructions of the build you see, with their real registers, run natively. **Nothing is sampled.** The kernel's results are the same bits as
without it, which a test checks.

| It shows | Kind |
| --- | --- |
| each instruction's step from one access to the next, and which array it is in | measured |
| lines and pages touched, and how many bytes of those lines were used | measured |
| reuse: how many other lines were touched before coming back to one | measured |
| the lines two threads both write, and which bytes each one touches | measured |
| the sizes of the caches, a line and a page | documented: what macOS reports |
| which cache would have had the line | **modelled** from the reuse: a cache that keeps the lines touched last, any line in any place, no prefetching, each thread with all of L2 |

So "beyond the first cache" means the data can't still be there by its size alone. A real cache can lose a line earlier, when too many share a set, and
a prefetcher can bring the next one early: a steady step through a big array is often quick although every line is new.

In the picture each array is a band, with low addresses at the top and time to the right. A cell has the colour of
the farthest cache anything in it needed; grey is data touched for the first time. Click it to list the accesses from that point one by one.

- One call from empty caches is recorded. **Second call** (`--warm`) lets a first call fill them.
- Two threads clash only while both run. What the first thread does before it starts others, or after it has joined them all, isn't counted.
- Recording changes how threads interleave, not which bytes each one touches, unless they take work from a shared queue. A line that is handed over
  under a lock is listed too: it moves between cores all the same.
- What library functions do inside isn't seen, except `memcpy`, `memmove`, `memset` and `bzero`, counted as one access a line. The view names the others.
- ARM builds only. Up to 64 MB of buffers. After 15 seconds the recording stops, and the view says at which access.

## For agents

`--json` holds `kind` and `sources` beside the numbers, and rows are the same numbers in both commands and in the page's listing.

| `cycles` | |
| --- | --- |
| `cycles`, `limit`, `bounds` | cycles a turn, the reason in words, and each limit alone |
| `chain.rows`, `held` | the longest chain, and what a settled turn is spent on |
| `steps` | each instruction of each turn shown: `in`, `could`, `start`, `end`, `out`, and `waits` with the instruction waited for |
| `check` | with `--run`: measured cycles a turn |

| `memory` | |
| --- | --- |
| `rows` | each load and store: `array`, `count`, `strides`, `pattern`, `levels` |
| `arrays` | `lines`, `pages`, `used` and `fetched` bytes |
| `reuse.bins`, `levels` | the histogram, and what it means for these caches |
| `sharing` | lines several threads used, with the bytes, reads and writes of each |
| `threads[].seen` | the accesses asked for with `--first` and `--count`: number, row, address, other lines since (-1 the first time) |

## Files

| File | What it does |
| --- | --- |
| `cpu/cycles.py`, `cpu/arm64.py`, `cpu/costs/` | the schedule, what each ARM instruction needs, and the measured costs |
| `cpu/memory.py`, `cpu/memtrace.h` | adds the calls, and records |
| `cpu/deep.py`, `cpu/deepcli.py` | what both share, and the commands |
| `cpu/web/deep.js`, `deep.css` | the two tabs |
| `explorer_tests/test_deep.py`, `explorer_tests/deep/` | cases whose answer can be worked out by hand: `python3 -m unittest explorer_tests/test_deep.py`, about a minute |
