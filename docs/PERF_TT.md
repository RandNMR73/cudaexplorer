# Why is this slow, on Tenstorrent

The backend is `perf/backends/tt`. It explains a TT-NN or tt-metal program on Wormhole or Blackhole, core by core, from what tt-metal's own
profilers write. [PERF.md](PERF.md) has the command and [FORMAT.md](../perf/FORMAT.md) the record.

**Nothing here has run on a Tenstorrent card yet.** The parsers were checked on reports others recorded on real cards. The step from evidence to
cause was checked only on logs written for the tests. [What is proven](#what-is-proven) says which is which.

## Four ways in

| You have | Run | Numbers are |
| --- | --- | --- |
| a saved report | `python3 explorer.py why ops_perf_results.csv:Matmul` (or `profile_log_device.csv`, or a program's id in place of the name) | `recorded` |
| a card in this computer | `python3 explorer.py why --on tt program.py:Matmul` | `measured` |
| any program at all, and a card in this computer | `python3 explorer.py why --on tt --run ./app its arguments` | `measured` |
| a card somewhere else | `python3 perf/backends/tt/remote.py run HOST program.py:Matmul` | `measured` |

A program is a TT-NN script or a built tt-metal binary, unchanged. Without `:NAME` the answer covers the whole run with the gaps between operations.
A bare-metal kernel (`.c`) is refused: [ttsim](../tt/README.md) checks what it computes and isn't cycle-accurate, so it can't be timed.

### Any language

Everything that runs on a card goes through tt-metal, and tt-metal writes the logs. So the tool reads those, whatever the program was written in, and
gets back to the source from what each layer leaves in them:

| Written in | What is named | Where the name comes from |
| --- | --- | --- |
| TT-NN, Python or C++ | the operation and its kernel files; for a script also the Python line | the operations report or the Inspector's log; the line from the TT-NN report, or from starting the script |
| TT-Metalium, C++ | the kernel files, and the lines of zones marked with `DeviceZoneScopedN` | the Inspector's log; the device log |
| tt-lang | the thread, and with `TTLANG_AUTO_PROFILE=1` the line of the program | the file tt-lang writes for each thread; its zones, named after thread and line |
| PyTorch, JAX or ONNX through tt-mlir, TT-Forge or tt-xla | the TT-NN operation and its kernel files; the model's line from a report by `ttrt perf` | as TT-NN; the report's `LOC` column |

Operations with their kernels are the record's `stages`, and lines are its `lines`. A name that isn't in the logs is left out, and a caveat says what
would put it there. **None of these has been tried on a card**: `python3 explorer.py hardware` lists every one as untested. The TT-NN part was
read from real reports; what tt-metal, tt-lang and tt-mlir write was taken from their source code.

A TT-Metalium program gives its programs no id, so all of them are logged as 0. They are told apart by time, since a core runs one program at a
time. On the real reports here, with every id wiped, that finds exactly the same programs, cores and times again. Two programs that ran at the same
time on different cores would be shown as one. When several different programs were built, nothing says which run was which, so their kernels are
listed and not matched to runs.

`--run` starts the command once, in the current folder, with its own arguments and nothing changed but environment variables. Those turn the
profilers on and send tt-metal's logs to a temporary folder. If the command fails, the error gives its exit code. One run can't hold everything: to
see why data was late, set `TT_METAL_DEVICE_PROFILER_NOC_EVENTS=1` and run it again, though times are then longer.

It needs a card in `/dev/tenstorrent` and a tt-metal built with its profiler (Tracy), and the program must close its device. A program on several
hosts, or one that sets `TT_METAL_PROFILER_DIR` itself, isn't covered.

### On another computer

    python3 perf/backends/tt/remote.py check HOST       # reads what is there, changes nothing
    python3 perf/backends/tt/remote.py run HOST program.py
    python3 perf/backends/tt/remote.py grade HOST       # the planted programs and the proofs
    python3 perf/backends/tt/remote.py again perf-tt-runs   # explains saved runs again without a card; never a grade

`HOST` is a name from your SSH config, or `here`. It needs a card in `/dev/tenstorrent`, and a Python with `ttnn` built with Tracy (tt-metal's
profilers refuse to start without). Name that Python with `--python`, or activate it with `--setup 'source ~/env/bin/activate'`. Only the program
and the files beside it that it imports are copied, into one new temporary folder that is deleted at the end. Nothing is installed.
The logs stay here in `perf-tt-runs`.

## How it decides

A program runs once with zones, buffer-wait totals and hardware counters. If that leaves the cause open it runs again with the NoC trace,
and on Blackhole a third time with the streaming profiler, which times the waits of the data-movement cores too.

Time is averaged over the cores that took part. In each core, math counts first, since a wait elsewhere costs nothing while the matrix unit works:

| Evidence | Cause | `detail` |
| --- | --- | --- |
| `MATH_COUNTER` | `compute` | matrix and vector units |
| `cb_wait_front` / `cb_reserve_back`, timed, with no trace | `dependency` | waiting on a circular buffer |
| the same, and the trace shows the data core waiting for transfers | `memory` | DRAM bandwidth, one DRAM channel, NoC congestion, small NoC transfers, or one transfer at a time |
| the same, and it waits for a semaphore | `sync` | waiting for another core |
| the same, and neither explains the gap | `scalar` | work on a data-movement RISC-V core |
| `WAITING_FOR_SRCA_VALID`, `..._SRCB_VALID` | `dependency` | unpack-bound |
| `WAITING_FOR_NONFULL_SEM_1` | `dependency` | pack-bound |
| no instruction ready on the math thread, and not stalled | `frontend` | Tensix instructions not issued in time |
| kernels ended before the last core's | `imbalance` | cores that finished early |
| under a quarter of the grid used | `occupancy` | cores left unused |
| gaps between programs; firmware before and after the kernels | `launch` | gaps between operations |
| a collective operation, or fabric writes in the trace | `transfer` | chip to chip |

Counters can't see a RISC-V core polling a buffer, a semaphore or a barrier, so zones and counters are used together. What neither covers stays
`unexplained`, with the capture that would explain it as a caveat.

The limit is the largest of: the math cycles counted, spread over the whole grid; tt-metal's own model (`PM IDEAL`); and the DRAM bytes in the
trace over the documented peak. It is always `modelled`. So is a link's load: the trace's bytes along the documented route.

### What to doubt

- **2,000 cycles for a round trip.** tt-metal's trace has no barriers, so a gap up to that long after a transfer counts as waiting for it and the
  rest doesn't. No document gives the figure; it is an assumption (`ROUND_TRIP` in `noc.py`). `lookup.py` and `decode.py` test it on a card.
- **Blackhole's DRAM** is taken to reach the 92% of peak that Wormhole's documentation measured.
- **The predicted ranges** are rules from how the hardware is documented to work. None has been compared with a run.
- **Profiling costs time.** Counters are read after the kernels end, so that part is cut off. The trace slows a program, so only its proportions and bytes are used.
- **tt-metal's own durations can be wrong.** On the Blackhole reports read here, one column of cores counts cycles from another reset, and tt-metal
  reports three hours for a 46 us program. The offset is constant, so those cores are moved onto the others' clock, and a caveat says so.
- **Older logs.** NoC words inside the device log changed layout between versions and carry no version, so only the JSON trace is read.

There is no cycle model for bare-metal kernels. The documentation gives the latency of Vector Unit instructions but not of the RISC-V cores'
issue and polling around them, and there are no published measurements of single kernels to check such a model against.

## Closer views of a report

    python3 explorer.py tt grid [REPORT] [--run ID]             every core on the chip's grid, and what its time went on
    python3 explorer.py tt core [REPORT] [--run ID] --core 1,2  its five RISC-V cores over time, its circular buffers, how busy its units were
    python3 explorer.py tt noc [REPORT or TRACE]                bytes on each link of both networks
    python3 explorer.py tt memory [REPORT or db.sqlite]         each memory level, what lies in L1 by address, and the traffic
    python3 explorer.py tt grid --list                          the recorded examples; with a REPORT, its programs

Add `--json` for the numbers. The same views are on the explorer's Tenstorrent page, under **Reports** (`/tt/chip.html`), and its address leads back to
the same report, program and core. They need neither a card, ttsim nor a compiler. Without a REPORT they show an example recorded elsewhere, and say so.

![The core grid of a recorded matrix multiply](tt-grid.jpg)

What a view shows depends on what was recorded. It says what is missing and what to set, and never fills it in:

| In the view | Needs | Limits |
| --- | --- | --- |
| kernels and firmware of the five RISC-V cores over time | `TT_METAL_DEVICE_PROFILER=1` | |
| parts of a kernel over time | `DeviceZoneScopedN("name")` in the kernel | 125 zones a program on each RISC-V core |
| circular buffers filling and emptying | the streaming profiler with sync events, Blackhole only | it gives each push, pop and wait, not how many tiles. The level counts pushes, is `modelled`, and is left out when pushes and pops differ in number |
| matrix unit, vector unit, unpackers, packer | `TT_METAL_PROFILE_PERF_COUNTERS=39` | one total a program: tt-metal v0.84.0 records no unit over time |
| barriers over time, and the links | `TT_METAL_DEVICE_PROFILER_NOC_EVENTS=1` | the links are worked out from the documented routes, so loads are `modelled` |

No saved example has buffers, counters or a NoC trace beside its device log. Those parts were tried only on logs that the tests write.
On Blackhole, two columns of Tensix tiles are switched off and a log doesn't say which, so the grid can't mark them.

![One Tensix over time, and what its report lacks](tt-core.jpg)

![One core's network traffic in a recorded all-gather](tt-noc.jpg)

### Memory

A Tensix has no cache for data worth the name. L1 is plain memory that the program manages, despite its name, and so are the RISC-V cores' local memories.
The caches are the small instruction caches and, on Blackhole only, 64 bytes of data cache in each RISC-V core. Blackhole's L2CPU tiles do have three levels
of cache, but no Tensix program goes through them. `tt memory` lists every level with its size, delay and bandwidth, and says where the documents give none.

| In the view | Needs | Limits |
| --- | --- | --- |
| L1 by address: circular buffers, tensors, free space | TT-NN's memory report, `db.sqlite`, beside the performance report or on its own. The view prints the setting | some launches record no circular buffers, from the program cache or not, so the gaps are called "free, or circular buffers". Kernel code has no address: it lies in tt-metal's own area at the bottom |
| sizes without addresses | `ops_perf_results*.csv` | kernel sizes are `recorded`, tensor sizes are `modelled` from their shapes |
| bytes to and from DRAM and each L1 | `TT_METAL_DEVICE_PROFILER_NOC_EVENTS=1` | bytes are `recorded`. Without it, DRAM traffic is `modelled` as each input read once and each output written once, which is the least it can be if all of each tensor is used |
| L1's ports, unpackers, packer | the performance counters | how busy they were, never bytes |

The map by address is checked on one real memory report, the one that belongs to the `blackhole-matmul` example: every piece is where the report's own tables put it.
That run was on one chip of a tray, and TT-NN files its tensors under the program's number for the chip (1) and its circular buffers under the tray's (0). The view reads both.
Where several chips' buffers differ and the numbers don't settle whose they are, it says so and draws none. No recorded report tries that case.

![L1 by address in a recorded operation, from its own memory report](tt-memory.jpg)

## The instruction atlas

Every Tensix instruction has a page at `/atlas/tt/NAME`, and the RISC-V cores' integer instructions at `/atlas/tt-riscv/NAME`. The listing of the
[Tenstorrent explorer](../tt/README.md) links to them, and agents use `instruction` and `find_instructions`. The times there are the documentation's,
not measurements.

## Formats

tt-metal v0.84.0 (`c40b7c5`), read from its source: `profiler.cpp`, `kernel_profiler.hpp`, `perf_counters.hpp`, `process_ops_logs.py`. Columns are
found by name, so a 13-column log from 2025 reads too. Unread rows are counted in a caveat.

| File | Gives |
| --- | --- |
| `profile_log_device.csv` | zones for each RISC-V core, wait totals (`ZONE_TOTAL`), counters (marker 9090) |
| `ops_perf_results*.csv`, `cpp_device_perf_report.csv` | operation names, fidelity, grid, tt-metal's model |
| `noc_trace_dev*_ID*.json` | transfers: from, to, bytes, time |
| `db.sqlite` | the Python line that called each operation, when the report has it |
| `kernels.yaml`, `programs_log.yaml`, `mesh_workloads_log.yaml` | the Inspector's: each program's kernel files, and the operation behind each run id |

[ttnn-visualizer](https://github.com/tenstorrent/ttnn-visualizer) already ranks operations and shows memory; use it for those. This adds one main
cause with shares that add up, and the same record as other hardware.

## What is proven

The planted programs are in `planted/`: 16, of which 8 are held out, written before any tuning. Their causes follow from how they were written.
**None has run on a card** (`"run_on_card": false` in `cases.json`), so there is no grade, and `python3 perf/check.py tt --grade` fails on a computer without one.

| A+ line in [FORMAT.md](../perf/FORMAT.md) | State |
| --- | --- |
| Right main cause | not proven: needs a card |
| Time explained | not proven: needs a card. Zones alone leave 28% to 75% unexplained on the recorded reports, so the counters have to earn it |
| Unmodified code | not proven on a card. The planted programs run unchanged against a stand-in for TT-NN, and a whole command against a script that writes made-up logs |
| First answer | not proven, and doubtful: opening a device and compiling kernels comes before the first number. A saved report takes under a second |
| Proof | not proven: needs a card |
| Agents | proven for saved reports: the command line and MCP return the same record |

To prove the rest, on a computer with one Wormhole card (n150 or n300), then again with one Blackhole (p100 or p150):

    python3 perf/backends/tt/remote.py check HOST
    python3 perf/backends/tt/remote.py grade HOST

That is about 175 program starts: up to 3 passes for each of 16 programs, and 10 runs for each of 13 fixes. At a guessed 20 to 40 seconds a start,
one to two hours a card. Expect some planted programs to need repair the first time: they were written against v0.84.0's source and never compiled.
Tune only on those marked `"held_out": false`.

## Chip facts

[chips/wormhole.json](../chips/wormhole.json) and [chips/blackhole.json](../chips/blackhole.json) hold each unit's size, speed and delays, and each memory level under `memory` (in the shared format, where registers count as `scratchpad`), with the page every figure comes from.
`pipeline` holds the stages an instruction goes through, `cores` the two kinds of core they are in and `work` what each class of instruction costs.
`python3 tt/chip_facts.py` writes them and `--check` opens each page and looks for the figure. None was measured here or taken from ttsim.
What the documents leave out is listed as unknown, such as Blackhole's L1 banks, or how many branches a RISC-V core remembers. Where two pages disagree (whether Blackhole's NC core has its own instruction memory), both are there.

## Tests

`python3 perf/backends/tt/tests/test_views.py` covers the closer views, memory and the chip facts.

    python3 tt/test_pipeline.py                         # the stages, and the model of a kernel's listing
    python3 perf/backends/tt/tests/test_tt.py
    python3 perf/backends/tt/tests/test_layers.py       # other languages, and whole commands
    python3 tt/isa/test_isa.py                          # the atlas: its bits, its links, and that its files are current

A few seconds, with no card, network or TT-NN. The remote run is tested against a pretend `ssh` and TT-NN; it says STAND-IN and never prints a grade.
