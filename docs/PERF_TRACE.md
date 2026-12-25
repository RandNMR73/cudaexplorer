# Reading a timeline another tool saved

    python3 explorer.py why FILE

It runs nothing and costs nothing. It takes a file from any machine and says what each stage took, who waited, which unit was last, and which
stage would shorten the run. `python3 explorer.py timeline FILE` draws it: see [TIMELINE.md](TIMELINE.md).

| File | From |
| --- | --- |
| `.txt` | [Helion](https://github.com/pytorch/helion)'s megakernel timeline |
| `.json` | [Intra-Kernel Profiler](https://github.com/yao-jz/intra-kernel-profiler), with its `_summary.json` beside it |
| `.mkprof` 1.2 | the `throughput` branch of [Megakernels](https://github.com/HazyResearch/Megakernels) |
| `.json` | any other Chrome trace that is an object with `traceEvents`. Each thread is a unit. Only its spans (`X`, `B` and `E`) are read: counters, async events and flow arrows are not, and a bare list of events is refused |

Any of them may be gzipped.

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
