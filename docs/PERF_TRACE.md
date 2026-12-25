# Reading what another tool saved

    python3 explorer.py why FILE

It runs nothing and costs nothing. It takes a file from any machine and says what each stage took, who waited, which unit was last, and which
stage would shorten the run. `python3 explorer.py timeline FILE` draws it: see [TIMELINE.md](TIMELINE.md).

| File | From |
| --- | --- |
| `.txt` | [Helion](https://github.com/pytorch/helion)'s megakernel timeline |
| `.json` | [Intra-Kernel Profiler](https://github.com/yao-jz/intra-kernel-profiler), with its `_summary.json` beside it |
| `.mkprof` 1.2 | the `throughput` branch of [Megakernels](https://github.com/HazyResearch/Megakernels) |
| `.json` | any other Chrome trace. Each thread is a unit. Only its spans (`X`, `B` and `E`) are read: counters, async events and flow arrows are not |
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

## Timelines from makers' tools

| Processor | What to run |
| --- | --- |
| Intel GPU | `unitrace --output-format json --chrome-kernel-logging PROGRAM`, then the `PROGRAM.PID.json` it writes. Its default is protobuf, which isn't read |
| anything ONNX Runtime drives | `SessionOptions.enable_profiling = True` |
| anything PyTorch's profiler sees | `prof.export_chrome_trace("trace.json")` |

Not read: Perfetto's protobuf, NVIDIA Nsight files, Instruments' `.trace`, `perf.data` (use `perf script`, or [linux_record.sh](PERF_LINUX.md)), VTune's folders.

## Timelines

- **Working time stays unexplained.** A timeline says when a stage ran, not what limited it.
- **What halving a stage saves** comes from replaying the run with that stage's work halved. Who released a wait isn't read from the file, so it is
  worked out twice: as if the last to finish before the wait released it, and as if everyone who had finished did. The range is those two answers. It is
  modelled, not measured.
- **Part of a run** (Intra-Kernel Profiler can record some blocks only) gives each stage's time, but not the launch's length or what a stage would save.
- **`.mkprof` can't compare SMs.** Each thread's times count from its own start, which the file doesn't keep.
- **`.mkprof` waits.** The exporter's default table calls event 5 a wait, but the kernels write 7. The reader uses 7 for files with that table.

## Grade

The planted timelines are made up by `perf/backends/trace/planted/make.py`. They test the reading and the reasoning, not a machine.

```
NO  tuned even.txt                     want compute     got None        unexplained 99%   0.02 s 
ok  tuned gate.txt                     want sync        got sync        unexplained 31%   0.0 s 
ok  tuned tail.json                    want imbalance   got imbalance   unexplained 30%   0.0 s 
ok  tuned ramp.json                    want launch      got launch      unexplained 14%   0.0 s 
NO  held  level.json                   want compute     got None        unexplained 99%   0.0 s 
ok  held  layers.txt                   want sync        got sync        unexplained 17%   0.01 s 
ok  held  hub.json                     want sync        got sync        unexplained 36%   0.0 s 
ok  held  heavy.txt                    want imbalance   got imbalance   unexplained 21%   0.0 s 
ok  held  stairs.json                  want imbalance   got imbalance   unexplained 37%   0.0 s 
ok  held  late.txt                     want launch      got launch      unexplained 14%   0.0 s 
FAIL  right main cause: 5 of 6
FAIL  time explained: 0 of 6 at 95% or more
pass  first answer: slowest 0.01 s
FAIL  proof: 0 of 5 fixes won inside the predicted range
```

- The healthy one gets no cause, rather than `compute`: a timeline can't show that work is at the machine's limit. It raises no false alarm.
- At most the waiting and idle time can be explained, so 95% is out of reach whenever units do real work.
- Proof isn't possible here: a saved timeline can't be run again.
