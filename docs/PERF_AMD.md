# Why an AMD kernel is slow

`why` reads what AMD's profiler, rocprofv3, recorded on a machine with an AMD card. Given a kernel instead, it runs it in AMD's emulator, which
can say what the kernel does but **not why it is slow**.

    python3 explorer.py why NAME_pc_sampling_stochastic.csv --on amd
    python3 explorer.py why stats_ui_output_agent_1_dispatch_2.csv:my_kernel --on amd
    python3 explorer.py why kernel.cl --on amd --target gfx1201                        # in the emulator, after amd-setup
    python3 explorer.py why program.hsaco:my_kernel --on amd                           # any language, from the built code object

| File | Made with | What it can say |
| --- | --- | --- |
| `stats_ui_output_….csv`, or `code.json` in the `ui_output_…` folder | `rocprofv3 --att` (thread trace) | the cycles of every instruction of the traced waves, split into working, stalled and idle. The folder also has each wave, so also each SIMD |
| `…_pc_sampling_stochastic.csv` | MI300 and later | where waves were, and the hardware's own reason for each stall |
| `…_pc_sampling_host_trap.csv` | MI200 and later | where waves were, without reasons |
| `…_kernel_trace.csv` | any | how long each dispatch took. It explains nothing alone, and gives the samples beside it a time and a name |

Counter files (`…_counter_collection.csv`) say how much happened, and hardly what the time went to. `--on trace` reads them: hit rates, bandwidth and waiting by kernel, see [PERF_TRACE.md](PERF_TRACE.md#counter-files).

## How time becomes a cause

| Recorded | Cause |
| --- | --- |
| An instruction executes or issues | `compute` |
| A vector, matrix or scalar unit is busy with another wave | `compute` |
| The same for a division, square root or other long instruction | `divide` |
| A wait for loads or stores, or a memory instruction that can't issue | `memory`, with global memory, local memory, scalar loads or stores in the detail |
| A barrier | `sync` |
| Waiting for an earlier result (samples only) | `dependency` |
| No instruction to issue (samples only) | `frontend` |

What stays **unexplained**, because AMD's documentation gives more than one reason for it: gaps between instructions in a thread trace (a
dependency, another wave's turn or an instruction cache miss), waits of under 100 cycles a time (nearly always waves competing to issue), and
samples with no reason. `memory` never says which cache or DRAM answered, since the recording doesn't.

## A kernel in the emulator

The cost is a number of instructions, labelled `simulated`. No cause gets any of it and all of it is unexplained, because a count can't say how
long anything took. `compare` won't call one version faster from it. A line's share is its share of the instructions.

What the counts do show comes as advice without a prediction: lanes switched off (`divergence`), waves of unequal length (`imbalance`), many
barriers (`sync`), divisions and square roots (`divide`), and loads whose lanes are scattered over many lines (`memory`). Each says what was
counted. Whether it matters for the time, only a card can tell. How to set the emulator up and how far it was checked:
[amd/README.md](../amd/README.md#running-a-kernel).

## Any language

Every language for AMD GPUs ends in the same file, a **code object**, and the emulator route starts there. It reads the kernels, instructions,
argument sizes and chip from the file, and the source lines, argument names and types from its debug information (build with `-g`). Without
that it shows no lines and says so.

| Give it | What happens |
| --- | --- |
| `.hsaco`, `.co`, `.o`, `.out` | read as it is. rocprofv3's thread trace saves the code objects of a program as `.out` files |
| a program or library with code objects inside | unpacked, from either of Clang's containers, compressed or not. `file:kernel` picks one |
| `.cl`, `.hip`, `.cpp`, `.c`, `.rs`, `.mlir`, `.ll` | built here first. No ROCm headers. Rust builds its core library once for each chip, which takes about half a minute and 48 MB |

Only `.cl`, `.hip` and `.hsaco` are AMD's alone; the others need `--on amd`. A kernel that calls a function the file doesn't have can be read
and not run, and the names are shown.

| Language | State |
| --- | --- |
| OpenCL C, C++, Rust, MLIR | planted programs run here with the right results, and lines, on five chips. **Untested** for causes, since nothing ran on a card |
| HIP, LLVM IR | run here, without planted programs. Untested |
| OpenMP offload | its kernels can be read. They can't run without AMD's OpenMP library for the GPU, which comes with ROCm and isn't here. Untested |
| Triton, PyTorch, Fortran | nothing here can build them, so nobody has tried one. They end in code objects too. Untested |

## A whole program

`why --on amd --run COMMAND` is refused: it needs an AMD card and its Linux driver. On a machine with them, record the program with AMD's
profiler, whatever language it is in, and give `why` the file:

    rocprofv3 --pc-sampling-beta-enabled --pc-sampling-method stochastic --pc-sampling-unit cycles --pc-sampling-interval 1048576 --kernel-trace --output-format csv -- python3 train.py

That is for MI300 and later. MI200 has only `--pc-sampling-method host_trap --pc-sampling-unit time --pc-sampling-interval 1`. The options are
from [AMD's guide](https://rocm.docs.amd.com/projects/rocprofiler-sdk/en/latest/how-to/using-pc-sampling.html); nobody here has run them. Ask for
CSV: rocprofv3's usual output is a database (`.db`), which isn't read here.

When there is a card, `--run` should do the same: start that command once, read the samples for every kernel, take lines from the code objects,
and name the Python or framework call above each kernel where one was recorded. `PROGRAMS` is left unset until that has run.

## What is proven

| | State |
| --- | --- |
| PC samples and dispatch times are read right | Proven on four files AMD recorded on its own cards and publishes. The shares match a count by hand |
| A thread trace is read right | Checked only on a file made up from AMD's description of the layout. AMD publishes no real one |
| The causes are right | **Not proven.** No planted program has ever run on a card |
| The emulator's results | The same as this Mac's processor for 326 expressions on each of five chips, and right for the example kernels. Never compared with a card |
| The advice helps | **Not proven**, so no gain is predicted |
| Limits, counters, local-memory bank conflicts | Not there |

The planted programs in `perf/backends/amd/planted` were written before any tuning, in OpenCL C, Rust, MLIR and C++. All run in the emulator, which gives no cause for any, so
`perf/check.py amd --grade` fails: 0 of 9 main causes, 0 of 9 explained, 0 of 8 fixes proven.

**Impossible without a card:** any time, any real stall, cache or DRAM behaviour, a predicted gain, and so the grade. rocjitsu also has a clocked
mode, but its documentation says it "makes no prediction of hardware latency", so it isn't used.

File layouts: ROCm/rocm-systems at `d116b53`, `projects/rocprofiler-sdk/source/docs/how-to`.
