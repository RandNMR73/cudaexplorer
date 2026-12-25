# Which data is slow

`why` says which line is slow. These three commands say which data: the array, the struct, the field, where it was made, and what another layout would do. The page is `/data/`.

```sh
python3 explorer.py layout FILE...           # structs: offsets, holes, cache lines, a better order. Runs nothing
python3 explorer.py data FILE...             # a whole program (.c, .cpp, .rs, .swift with a main), run and recorded here
python3 explorer.py data SCRIPT.py           # a script's NumPy arrays: strides, order, copies
python3 explorer.py data RECORDING.json.gz   # a recorded launch of a CUDA kernel (docs/LAUNCH.md)
python3 explorer.py parallel FILE:LINE       # do the turns of a loop depend on each other?
```

`--json` gives the same as data, `--page` opens the page on it. Agents reach them through `close_up` as `layout/data`, `layout/layout` and `layout/parallel`, and `next` offers them beside a bottleneck in memory or sharing.

## Structs

Offsets and sizes come from the debug information of a real build with your flags. The better order keeps every field aligned and puts the largest alignment first. It is given only with what stands against it: the struct is written to a file or a socket whole, is `packed` or `volatile`, is `repr(C)`, is shared with a device, or is filled by position. The search looks only at the files you give, so finding nothing is no proof. rustc orders fields itself, so Rust structs get no advice on order unless they are `repr(C)`.

## A program's data

The program is built twice with your flags. One build runs as it is and is timed. The other has a call before each load and store (clang's, rustc's and swiftc's own hooks for ThreadSanitizer, with our recorder behind them), and notes the address, the place in the code and the thread. Both run without a network and can write only to a temporary folder.

- **Names.** Globals and stack variables come from the debug information. A heap block is named after the variable it is assigned to at the first line of your own code that led to `malloc` or `new`. Its type is the container's, or the one in `sizeof` or `new`; failing that, the struct whose fields its accesses name. The answer says which.
- **Waiting.** The addresses are played through this chip's caches (`cache/chips`), modelled as least-recently-used, with lines passed between cores. Each thread gets a first cache of its own and all share one second cache, so a program with more threads than a cluster has cores is flattered a little. Each miss gets the time measured on an M3. Waits are added up as if none overlapped, so the sum ranks data. It is neither a time nor a bound on what can be won. A miss that goes on by a steady step costs less, since the chip fetches ahead; that a core follows 16 such streams at once is an assumption.
- **What if.** The same accesses are played again with the fields in another order, split into hot and cold, an array for each field, each element or each thread's fields on lines of their own, or rows and columns swapped. A change is advised only when the whole program's waiting falls by 5% or more. What was tried and turned down is listed too.
- **Lives.** For each place that makes blocks: how many, how many at once, how long they live, how much was never read.

A long run is sampled: one stretch of a million accesses in 2, 4, 8 and so on, evenly over the run, with twice the standard error beside each share. `--room` sets how many stretches are kept (16). Counts of misses are of what was kept.

What a sample costs, against a full recording of six of the planted programs: with 6 stretches kept, misses per access were off by at most 3.5%; with 3, by up to 15%, and of `goods.c` by 14% where the stated error was 6%, since three stretches are too few to judge an error by. The part of a line that is used comes out too high (30% for 17% at worst). The advice was the same each time. A change's misses are predicted less well too: `heat.cpp` exactly from a full recording, 19% too high from half of one.

Recording makes a program 5 to 33 times as slow (planted programs, an M3 that was also doing other work).

## Loops in parallel

Marks are put around one loop, and the recording is read turn by turn. A turn that reads what an earlier one wrote needs it to come first. One that only writes over it needs a copy of its own. Variables that live in registers can't be recorded, so they are read from clang's syntax tree: counters, sums, values each turn makes for itself, and values handed on. The answer holds for the inputs that ran. Other inputs may make two turns meet.

## NumPy

The script runs with a check at each operator, call and subscript: strides, order, size, whether the result is a copy, and the time. When an operation reads values that aren't side by side, it is timed again there and then, five times as it is and five times on a contiguous copy, in turns, and the fastest of each counts. That gain is measured. Assignments such as `a[i] = x` and modules the script imports aren't looked at.

## A CUDA launch

From the addresses of the few warps that were traced: how much of each 32-byte sector and 128-byte line is used, which arrays are arrays of structs, and which fields the kernel reads. Fields get names when the kernel's source is in the recording. An array for each field is played through the same cache model as the launch page.

## What it can't see

- What library functions touch by themselves, except `memcpy`, `memmove` and `memset`.
- The hardware's own counters. Cache misses here are modelled, never counted.
- Which memory a page is on in a machine with several (NUMA): a Mac has one.
- Programs on Linux: `data` and `parallel` need a Mac with an Apple chip. `layout` needs only clang and `dwarfdump`.

## How it is checked

`layout/tests/test_layout.py` holds offsets against clang's `-fdump-record-layouts`, and the player's misses against `cache/model.py`. `layout/check.py` runs programs whose answers were written down first (`layout/planted/cases.json`); with `--fixed` it also makes the advised change, records it again beside the prediction, and times both in turns.

| Program | Change | First-cache misses predicted, recorded with the change made | Cycles after, of before (middle of 9 pairs) |
|---|---|---|---|
| `lookup.c` | split | 3,054,458, 3,054,457 | 0.41 |
| `counters.c` | fields on lines of their own | 5, 5 | 0.32 |
| `column.c` | loops swapped | 262,399, 262,208 | 0.37 |
| `together.c` | an array for each field, which it advises against | 5,826,586, 5,826,324 | 2.28 |
| `letters.cpp` | elements on lines of their own | 38, 37 | 0.82 |
| `tree.c` | split, with a pool | 2,652,426, 2,965,698 | 0.77 |
| `goods.c` | order | 1,896,156, 1,896,157 | 0.81 |
| `heat.cpp` | loops swapped | 702,755, 702,755 (all recorded) | 0.59 |
| `workers.c` | elements on lines of their own | 11, 11 | 0.78 |

The misses on both sides are modelled, from two recordings, so this checks the prediction of a change and not the cache model. The cycles are measured, on an M3 with 8 cores and a load of 8, so they aren't final. An earlier `tree.c` split without a pool gained nothing (1.03), which is why the advice asks for one.

Nine programs were held out. On their first run 3 of 5 answers and then, on a second set, 3 of 4 were as written down; the faults they showed are fixed and all pass now.
