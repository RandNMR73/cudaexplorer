# Why an AMD kernel is slow

`why` reads what AMD's profiler, rocprofv3, recorded on a machine with an AMD card. It can't run a kernel: there is no card here, and AMD's
emulator isn't set up.

    python3 explorer.py why NAME_pc_sampling_stochastic.csv --on amd
    python3 explorer.py why stats_ui_output_agent_1_dispatch_2.csv:my_kernel --on amd

| File | Made with | What it can say |
| --- | --- | --- |
| `stats_ui_output_….csv`, or `code.json` in the `ui_output_…` folder | `rocprofv3 --att` (thread trace) | the cycles of every instruction of the traced waves, split into working, stalled and idle. The folder also has each wave, so also each SIMD |
| `…_pc_sampling_stochastic.csv` | MI300 and later | where waves were, and the hardware's own reason for each stall |
| `…_pc_sampling_host_trap.csv` | MI200 and later | where waves were, without reasons |
| `…_kernel_trace.csv` | any | how long each dispatch took. It explains nothing alone, and gives the samples beside it a time and a name |

Counter files are refused: they say how much happened and not what the time went to.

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

## What is proven

| | State |
| --- | --- |
| PC samples and dispatch times are read right | Proven on four files AMD recorded on its own cards and publishes. The shares match a count by hand |
| A thread trace is read right | Checked only on a file made up from AMD's description of the layout. AMD publishes no real one |
| The causes are right | **Not proven.** No planted program has ever run |
| The advice helps | **Not proven**, so no gain is predicted |
| Limits, counters, local-memory bank conflicts | Not there |

The planted programs in `perf/backends/amd/planted` were written before any tuning, and they build for MI300. `perf/check.py amd --grade` fails
all of them, because none can run.

**Impossible without a card:** any time, any real stall, cache or DRAM behaviour, a predicted gain, and so the grade.

**Possible with AMD's emulator, [rocjitsu](https://github.com/ROCm/rocm-systems/tree/develop/emulation/rocjitsu):** results, how often each
instruction ran, memory and wait counts, lanes in use, and local-memory bank conflicts on MI350. Not time: its documentation says that its
clocked mode "makes no prediction of hardware latency".

File layouts: ROCm/rocm-systems at `d116b53`, `projects/rocprofiler-sdk/source/docs/how-to`.
