# One job on many devices

    python3 explorer.py job FOLDER                    # join the recordings in a folder, save the answer, open the page
    python3 explorer.py job FOLDER --text             # the same as text; --json for data
    python3 explorer.py job part FILE... --out DIR    # summarise recordings where they are, on each machine by itself; then join the small files
    python3 explorer.py job scale A.job B.job ...     # the same job at several sizes: speedup, efficiency, what limits it

Put one recording for each process or device into a folder. The answer says who holds up the others and why, what exchanging data costs, how much of it is
waiting for the last one to arrive, which links are slow, and what to fix first with the most it could save. The page is at `/job/`. The agent tool is `job`,
and `next` uses the answer like any other. Nothing leaves this computer.

## What it reads

| Recording | How to make it | Tried on |
| --- | --- | --- |
| PyTorch's profiler | `export_chrome_trace`, one file for each rank, `.gz` or not | made-up files only |
| Nsight Systems | `nsys export --type sqlite`. It can hold several GPUs, and MPI | made-up files only |
| rocprofv3 | its `rocpd` database | made-up files only. Its unit of time isn't stated; ns is assumed |
| XProf | `.xplane.pb`, all chips of a host in one file | a real training step on a 4-chip TPU v6 Lite |
| Your own marks | `job/mark.py`, `job/mark.h`, or `job/pmpi.c` for MPI | real jobs of 4 processes on one Mac, with a stand-in for MPI |
| A saved answer of `why` with `part` and `steps` | [FORMAT.md](../perf/FORMAT.md) | made-up files only |

Parts are matched by rank, device, host and step. A missing rank, a rank that is there twice, two jobs in one folder, exchanges that don't match in operation or
size, and files that aren't recordings are all said in the answer. `job.json` in the folder can hold `{"links": {"inside a machine": {"bytes_per_second": ...}}}`.
Without it the limits come from the folder `topology` that `job/capture.sh` makes, or stay unknown.

## How it reasons

- **Waiting and moving.** Nobody leaves an all-reduce, all-gather, reduce-scatter, all-to-all or barrier before the last one came. So whoever came last was in it
  the shortest: that time is moving the data, and what the others spent beyond it is waiting. This needs no shared clock. For a send and its receive it does, and
  whatever is closer than the clocks' error stays "not split". So do broadcast, reduce, gather and scatter.
- **One clock.** Each exchange bounds how far two clocks are apart: a rank can't leave before another came. Offset and drift are fitted to the exits, and the error
  shown is the distance to those bounds, not a spread. A barrier in every step makes it small; with long exchanges only, it is as large as the shortest of them.
- **Late.** A rank is late in a step when its own time (without waiting, and without exchanges that can't be split into waiting and moving) is above the middle one's by 2% of the step, and by more than many healthy ranks scatter.
  The same one in most steps is "always". Several slow at once, such as all of one machine, are found together.
- **Why it is late.** Its input, its host's work, more items or kernels than the others, or slower at the same work. If the recording doesn't say how much work each rank
  had, it says that these can't be told apart. Ranks at the ends of a slow link aren't blamed for it.
- **At most.** The longest chain goes back from the end of the run, and at each wait on to the rank that was waited for. What fixing one thing could save is the smallest
  of three bounds: what the chain shows, what the steps would lose down to the next slowest, and how much more the rank did than the middle one. It is no prediction.
- **Efficiency.** Load balance times communication, as the POP project defines them, from one run. From four sizes on, `scale` also fits the universal scalability law
  (modelled), and never speaks of more than twice the largest size.

Computing isn't judged: a GPU that runs kernels all the time can still be slow. Explain one rank's own recording for that.

## Scale

A recording is read as a stream into a summary of bounded size: at most 8,192 exchanges kept one by one, beyond that every 2nd, 4th ... step, and sums over all
of them. Summaries are joined a few at a time, in any order, and the recordings aren't read again.

Measured on an Apple M3 with 4 processes, from **made-up** recordings of 100 steps with one slow rank, which it found each time (`job/tests/scale.py`):

| Devices | Exchanges | Logs | Summarise and join | Most memory in a process | The `.job` file | The answer from it |
|---|---|---|---|---|---|---|
| 256 | 51,200 | 6 MB | 2.5 s | 41 MB | 0.3 MB | 0.2 s |
| 1,000 | 200,000 | 28 MB | 2.6 s | 60 MB | 1.0 MB | 0.1 s |
| 10,000 | 2,000,000 | 236 MB | 32 s | 306 MB | 9.7 MB | 0.3 s |

The page had all its data for 10,000 devices 0.8 s after it was opened, on the same computer.

One **made-up** PyTorch trace of 5,000,000 events (63 MB packed) became a summary of 239 kB with at most 405 MB of memory and 81 s of processor time, on a Mac that was busy with other work.
A trace's memory grows with its events; a job's grows with its devices.

## How it is tested

`job/planted/answers.json` was written before the recordings it is about. They are **made up** by `job/planted/make.py`, and say so in every file, answer and page.
Each saving is held against the same job without its fault. The file also says what came out wrong at first, and which cases the reasoning was changed on. A third set, `third_set.json`, was written last and run once, untouched: five of its six cases came out right, and the sixth showed a fault that is now fixed.
`job/examples/` has two real jobs with faults put in, and `expected.json` was written before they first ran. Its answers for the C job were wrong at first and the profiler right: only one rank had a warm row, and rows of zeros are faster on that Mac. `first_run` there says what came out.

    /usr/bin/python3 job/tests/test_job.py       # a few seconds
    /usr/bin/python3 job/tests/test_real.py      # real processes on this computer; wants a quiet one
    /usr/bin/python3 job/tests/scale.py devices FOLDER 10000

`perf/check.py manydevices --grade` doesn't give an A: it counts computing as unexplained, and a job's recordings can't say what limited the computing.

## What a real run must show

No real run on several GPUs has been read yet. `bash job/capture.sh OUT` makes one on a Linux machine with NVIDIA GPUs and PyTorch. Two GPUs are enough for most,
four for all of it. It installs nothing and sends nothing. It records:

| Folder | What is put in | What must come out |
| --- | --- | --- |
| `healthy` | nothing | no rank always late |
| `more_work` | rank 1 runs half as many layers again | rank 1, always, more work |
| `same_kernels` | rank 1's matrices are larger, the kernels as many | rank 1, always, "slower or more data", not certain |
| `input` | rank 1 sleeps 30 ms for each batch | rank 1, always, its input |
| `changes` | another rank gets more work in each step | a different rank late each time |
| `late_sender` | rank 0 sleeps 20 ms before it sends | the ranks after it wait for rank 0 |
| `links` | 256 MB between every pair | each link's speed beside its limit |
| `exposed`, `hidden` | the same all-reduces, without and with computing behind them | hidden near 0, then most of it |
| `groups` | all-reduces in halves and in all (4 GPUs) | both kinds of groups, matched |
| `size_1`, `size_2` ... | `healthy` on fewer GPUs | the curve |
| `nsys` | `more_work` through Nsight Systems | the same rank and the same split as PyTorch's profiler gives |
| `topology` | `nvidia-smi topo -m`, `nvlink -s`, PCIe width, `ibstat`, clocks and temperature before and after | the links' limits |

Every run also times the same steps without the profiler, so that its cost can be told.

## Not covered

- Which link an all-reduce used: no recording says. Its speed is given for each group, from the bytes of the best known way to do it (modelled).
- Nsight Systems doesn't say which ranks an NCCL exchange was between, so all of them are taken as one group.
- Several machines, NUMA and InfiniBand have only been read from made-up files.
- `job/pmpi.c` marks blocking calls and waits. Other non-blocking collectives, one-sided calls and calls from several threads are missing.
