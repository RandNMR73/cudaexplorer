# Reading what another tool saved

    python3 explorer.py why FILE

It runs nothing and costs nothing. It takes a file from any machine and says what each stage took, who waited, which unit was last, and which
stage would shorten the run. `python3 explorer.py timeline FILE` draws it: see [TIMELINE.md](TIMELINE.md).

| File | From |
| --- | --- |
| `.txt` | [Helion](https://github.com/pytorch/helion)'s megakernel timeline |
| `.json` | [Intra-Kernel Profiler](https://github.com/yao-jz/intra-kernel-profiler), with its `_summary.json` beside it |
| `.mkprof` 1.2 | the `throughput` branch of [Megakernels](https://github.com/HazyResearch/Megakernels) |
| `.json` | any other Chrome trace, the format most profilers can write. Each thread is a unit. Spans are read, asynchronous ones too. Counters and flow arrows are counted and left out |
| `.json`, a bare list | the same format as ONNX Runtime writes it, also when the tool was stopped before the last bracket |

Any of them may be gzipped, up to 512 MB unzipped.

## Profiles: samples or counts by function

A name that isn't in the first column needs `--on trace`.

| File | From | Tried on |
| --- | --- | --- |
| `.pb.gz`, `.pb`, `.pprof` | pprof: Go's `runtime/pprof` and many others | a real file of Go 1.27 |
| `.cpuprofile` | V8: `node --cpu-prof`, Chrome's Performance panel | a real file of Node.js |
| `.txt` | `perf script > FILE.txt` on any Linux machine | its documentation |
| `.folded`, `.collapsed`, `.txt` | collapsed stacks: `py-spy record -f raw`, async-profiler, flame graph scripts | its documentation |
| `.speedscope`, `.json` | [speedscope](https://www.speedscope.app): `py-spy record -f speedscope`, rbspy | its documentation |
| `.callgrind`, `callgrind.out.*` | `valgrind --tool=callgrind`: instructions, not time | its documentation |

The answer names the hottest functions and lines. **It says where, not why**: only functions whose names say that they wait, or that clean up a language's memory,
get a cause, and the rest is unexplained. Folders and labels in the file are left out of the answer.

## What each reader of GPU recordings was tried on

| Recording | Real files read | Right causes known |
| --- | --- | --- |
| PyTorch's profiler | 7, from HolisticTraceAnalysis's test data | none: nobody has written them down |
| Nsight Compute's CSV | 9, from public repositories | none: nobody has written them down |
| rocprof's counter files | 4, from public repositories | none: nobody has written them down |
| Nsight Systems' SQLite export | **none: only made-up files.** Compare its totals with Nsight Systems | none |
| PyTorch's memory snapshot | **none: only made-up files.** Compare its totals with [PyTorch's viewer](https://pytorch.org/memory_viz) | none |

The real files show that a format is read, not that a cause is right. The last two readers say so under every answer. An answer about time from PyTorch's profiler, Nsight or rocprof with more than half
unexplained says that in its first sentence.

## Timelines from makers' tools

| Processor | What to run |
| --- | --- |
| Intel GPU | `unitrace --output-format json --chrome-kernel-logging PROGRAM`, then the `PROGRAM.PID.json` it writes. Its default is protobuf, which isn't read |
| anything ONNX Runtime drives | `SessionOptions.enable_profiling = True` |

Not read: Zstandard files (`zstd -d` first), Perfetto's protobuf, NVIDIA's own `.ncu-rep` and `.nsys-rep` (export them, see below), Instruments' `.trace`, `perf.data` (use `perf script`, or [linux_record.sh](PERF_LINUX.md)), VTune's folders.

## PyTorch's profiler

    prof.export_chrome_trace("trace.json")       # then: python3 explorer.py why trace.json

Read from [Kineto](https://github.com/pytorch/kineto) at ae1f4eb and PyTorch at ae3ed2f (both of December 2026), and files with the category names of 2022. CUDA and ROCm.
A file without GPU work is read as any other Chrome trace.

**What the GPU did at every moment** adds up to the whole run. A kernel counts before a collective, that before a copy, and the rest is idle. Several GPUs are averaged.

| Idle | Told by | Cause |
| --- | --- | --- |
| the next work's call hadn't begun, and the host was in the data loader | `enumerate(DataLoader)` labels | `waiting` with workers, `overhead` in the main process |
| … in operators or Python | the innermost event, with its line when `with_stack=True` | `overhead`, or `storage` for reading files |
| … in a driver call | the call's name | `launch`, or `sync` when it waits for the GPU |
| inside the call, and up to 10 us after it | the link from the call to its kernel | `launch` |
| longer after the call | the link | none: it was queued, and the file doesn't say for what |
| the host shows nothing, or the work has no link | | none |

- **Collectives alone** count as `network`, copies alone as `transfer`. Beside them stands how much of the collectives' time had a kernel running with it.
- **The chain** goes from the end of the run back through what each piece had to wait for: its call, the work before it on its stream, or the stream it was told to wait for.
  *Saves at most* is a part's time on it.
- **Steps** (`prof.step()`) are compared, and the slow one is explained. A step without GPU work is left out.
- Set `record_shapes=True`, `with_stack=True` and `profile_memory=True` to also get shapes, Python lines, and memory over time.
- The kernels' own time stays unexplained: that needs counters.

The planted files are made up by `planted/ml_make.py`, with the answers first in `planted/ml_answers.json`. The reader was also run on real public traces that are
not in this repository (`tests/data` of [HolisticTraceAnalysis](https://github.com/facebookresearch/HolisticTraceAnalysis)). Nobody has written down their right answers, so they show that the files are read, not that the causes are right.

## Counter files

    ncu -i report.ncu-rep --csv --page details --print-details all > details.csv
    ncu -i report.ncu-rep --csv --page source --print-source cuda,sass > source.csv        # stalls by line; build with -lineinfo
    ncu -i report.ncu-rep --csv --page raw > raw.csv
    rocprofv3 --pmc SQ_WAVE_CYCLES SQ_ACTIVE_INST_ANY SQ_WAIT_ANY TCC_HIT_sum TCC_MISS_sum --output-format csv -- PROGRAM

Then `python3 explorer.py why details.csv`. Read from exports of 2021 to 2026, and rocprof's long table (`…_counter_collection.csv`) and wide one (`pmc_perf.csv`). `--print-source` needs a
Nsight Compute of 2025.

- **By kernel**: hit rates, memory traffic, occupancy, stall reasons. Each number names the counters it came from.
- **NVIDIA's time** splits into SMs without work, instructions issued, lanes that sat out, and waiting by stall reason. Without the table of stalls, Nsight's own sentence about the largest one is used,
  and the rest is unexplained. A stall in `short_scoreboard` names no cause here: only the source page shows the instruction behind it.
- **Waiting for memory** splits between L1, L2 and device memory by hit rates and an L4's latencies. That part is modelled.
- **The source page alone** gives shares of warp samples, not of time, so nothing is said about what a fix saves.
- **AMD's counters** say how long waves waited, not for what. The formulas are rocprof-compute's.

## Nsight Systems

    nsys profile --trace=cuda,nvtx,osrt --gpu-metrics-devices=all -o run python train.py       # metrics are optional
    nsys export --type sqlite run.nsys-rep
    python3 explorer.py why run.sqlite

Written from the SQLite schema in the Analysis Guide of Nsight Systems v2026.6. The file is opened read-only.

- **Idle time** is explained as for PyTorch: by the CUDA call, system call or NVTX range the host was in when the GPU had nothing to do. Host work with none of these stays unexplained.
- **Steps** are the NVTX ranges called step, iteration, batch or frame. Without them the whole run is one.
- **Copies** say whether the host's memory was pinned. The time only a copy ran is `transfer`.
- **Hardware samples** (SM activity, memory, links) are averaged over the explained part, straight from `GPU_METRICS`. When the file doesn't say which card is which CUDA device, every card's are shown.
- **CUDA's device numbers belong to a process.** Two processes that each used their device 0 are told apart when the file has the table for it.
- Up to 3 million events. `.nsys-rep` itself is a closed format and isn't read.

**Never tried on a real export:** none was found in public. The planted files (`planted/nsys_make.py`, answers first in `planted/nsys_answers.json`) follow the documented schema, so they show that the reasoning
holds and not that every version's file reads.

## PyTorch's memory snapshot

    torch.cuda.memory._record_memory_history(max_entries=100000)       # at the start of the program
    torch.cuda.memory._dump_snapshot("memory.pickle")                  # at the end, or when memory runs out

Then `python3 explorer.py why memory.pickle`, and `python3 explorer.py flame last --by line` for the graph's data.

- **At the peak and at the end**: what tensors held, by the program's own line. The history is a ring, so what was held before it begins is worked out from the blocks at the end and the frees.
- **When memory ran out**: full, or enough free memory in pieces that are too small, or a large enough piece that belongs to another stream or pool.
- **What keeps growing**: a line that leaves memory behind in nearly every rise and fall of the whole. At least 5 are needed, and each must free 4 times what is left, so a large leak in few steps is missed.
- **It says nothing about time**, and only PyTorch's own allocator is in it.
- **Safe to open.** The file is a pickle, which can run code when Python's own reader opens it. `plain_pickle.py` knows only the instructions that build plain data and stops at any other.

**Never tried on a real snapshot.** The planted ones (`planted/memory_make.py`, answers first in `planted/memory_answers.json`) follow PyTorch's source on its main branch in December 2026.

## Timelines

- **Working time stays unexplained.** A timeline says when a stage ran, not what limited it.
- **What halving a stage saves** comes from replaying the run with that stage's work halved. Who released a wait isn't read from the file, so it is
  worked out twice: as if the last to finish before the wait released it, and as if everyone who had finished did. The range is those two answers. It is
  modelled, not measured.
- **Part of a run** (Intra-Kernel Profiler can record some blocks only) gives each stage's time, but not the launch's length or what a stage would save.
- **`.mkprof` can't compare SMs.** Each thread's times count from its own start, which the file doesn't keep.
- **`.mkprof` waits.** The exporter's default table calls event 5 a wait, but the kernels write 7. The reader uses 7 for files with that table.

## Grade

The planted timelines are made up by `make.py` and `ml_make.py` in `perf/backends/trace/planted/`. They test the reading and the reasoning, not a machine.
The counter files, the Nsight Systems exports and the memory snapshots aren't in this grade, only in their own tests.

```
NO  tuned even.txt                     want compute     got None        unexplained 99%   0.17 s 
ok  tuned gate.txt                     want sync        got sync        unexplained 31%   0.0 s 
ok  tuned tail.json                    want imbalance   got imbalance   unexplained 30%   0.01 s 
ok  tuned ramp.json                    want launch      got launch      unexplained 14%   0.0 s 
NO  held  level.json                   want compute     got None        unexplained 99%   0.01 s 
ok  held  layers.txt                   want sync        got sync        unexplained 17%   0.03 s 
ok  held  hub.json                     want sync        got sync        unexplained 36%   0.0 s 
ok  held  heavy.txt                    want imbalance   got imbalance   unexplained 21%   0.01 s 
ok  held  stairs.json                  want imbalance   got imbalance   unexplained 37%   0.0 s 
ok  held  late.txt                     want launch      got launch      unexplained 14%   0.0 s 
ok  tuned torch_loader.json.gz         want waiting     got waiting     unexplained 40%   0.02 s 
ok  tuned torch_ops.json.gz            want overhead    got overhead    unexplained 20%   0.28 s 
ok  tuned torch_item.json.gz           want overhead    got overhead    unexplained 30%   0.09 s 
ok  held  torch_comm.json.gz           want network     got network     unexplained 35%   0.01 s 
ok  held  torch_copy.json.gz           want transfer    got transfer    unexplained 29%   0.01 s 
ok  held  torch_single.json.gz         want overhead    got overhead    unexplained 25%   0.0 s 
ok  held  torch_malloc.json.gz         want launch      got launch      unexplained 20%   0.02 s 
ok  held  torch_file.json.gz           want storage     got storage     unexplained 39%   0.01 s 
NO  held  torch_full.json.gz           want compute     got None        unexplained 100%  0.08 s 
FAIL  right main cause: 10 of 12
FAIL  time explained: 0 of 12 at 95% or more
pass  first answer: slowest 0.08 s
FAIL  proof: 0 of 10 fixes won inside the predicted range
```

- The healthy ones get no cause, rather than `compute`: a timeline can't show that work is at the machine's limit. They raise no false alarm.
- At most the waiting and idle time can be explained, so 95% is out of reach whenever units do real work.
- Proof isn't possible here: a saved timeline can't be run again.
