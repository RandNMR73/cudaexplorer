# Programs over time

A light recorder that can stay in a program for hours, a history to search, and an answer to "did it get slower, by how much, where, and since which commit". Everything stays on this computer.
Needs a Mac with an Apple chip and clang to record; the history, comparisons and other profilers' files work anywhere.

| Command (after `python3 explorer.py`) | |
| --- | --- |
| `record --run ./server --port 8000` | runs the program once, with the recorder in it, until it ends. The version is the git commit; `--version` and `--label size=large` name it yourself |
| `status`, `record --stop [ID]` | what is being recorded now; ends a recording and leaves the program running |
| `history --runs`, `history --top` | versions of each program with their usual time; the functions that took most. Narrow both with `--program --version --function --since 7d --until --label` |
| `compare --program server A B` | A and B: versions, times (`14d..7d 7d..`) or lists of run ids |
| `guard --against main --run ./bench` | exits with 3 when this folder's version is more than 3% slower (`--limit`), else 0; `--strict` gives 4 for "can't tell". `--json` has the reason |
| `bisect --good v1.2 --run ./bench` | finds the commit that made it slower |
| `history --read FILE... --program P --version V` | puts other profilers' files in; `compare FILE FILE` sets two against each other |
| `history --give FILE`, `history --take FILE...` | merges the history of other computers, in any order, any number of times |

The page is `/profile/time.html` (**Over time** on the program profiler). Agents have `recorded`, `record_program`, `guard` and `find_slower_commit`, with small answers.

## Recording

Once in every 20 ms, at a random moment of them, the recorder looks at every thread. One that has a core stands for the time between looks, one that sleeps or waits for a core for nothing, and the sums are scaled to the processor time the
kernel counted. Work the looks can't have seen, such as threads that lived for a moment, is shown as that and isn't shared out. A few looks say little: one minute of a program that works a fifth of the
time has some 400 at its work, so a function with half of it is known to about 5 points.
On a crowded Mac there are fewer looks: at a load of 30 to 300, parts with 12.5% each came out at 5 to 18% in single recordings of 9 s. It reads the
stacks of native programs and of Python 3.9, 3.11 and 3.13 to 3.15. When its own work passes its budget it looks less often. It prints its cost at the end, measured: its thread's processor time and
instructions against the program's. On an Apple M3 a busy program paid 0.08% of its time, and one that slept nearly all of 41 s cost 0.1% of one core, which was 47% of the little it used itself.
It sees processor time only; for waiting, memory and locks use [`why`](PERF_WHOLE.md).

Nothing runs unless you start it, nothing outlives the program, and `status` always lists it. If the recorder is killed, the program goes on, and the next recording picks up what was left. Apple's own programs
and hardened ones refuse the recorder: then only totals are kept, and it says so.

## The history

One SQLite file, `~/.cache/kernel-explorer/history.db`, beside the saved answers, which `history` searches with the same words. A path of calls is kept once, however many profiles have it. Paths belong to a version and a
minute (later an hour or a day), not to a run, so `--function` also lists a run that shares its minute with one that called it.
Minutes are merged into hours after 3 hours, and hours into days after 14 days. Over the limit (200 MB, or `KERNEL_EXPLORER_HISTORY_MB`) the oldest detail goes first: minutes, hours, small paths, then the
oldest paths and lines. The sums stay. Every computer's runs keep their owner, and all sums are whole numbers, so merging gives the same history in every order.

To put a job on many devices in, call `always.store.Store.put(run, start, program, version, labels, amounts, facts, paths, spots)`. For a whole run give `facts`
`{"complete": True, "wall": ns, "whole": {"user": ns, "system": ns, "instructions": n}}`: its time and instructions are then compared.

## Slower, faster, or can't tell

- The test compares ranks, so one odd run can't decide, and a verdict is wrong at most about 1 time in 100 when nothing changed. Many functions tested at once are held to the same.
- `guard` and `bisect` run the versions in turns, in random order, so a Mac that warms up slows both. Runs from different moments need a clearer difference.
- Load, heat and slow cores are noted with each run. When they differ, or are too much, the times are called spoiled and give no verdict. The count of instructions still tells more work from less, and is called
  that, not slower.
- Heat acts through the clock, which is measured for every run. So heat spoils the times when only one side had it, or when the clock isn't known; a clock that differs by more than 5% spoils them on its own.
- Rare slow runs are tested by themselves: the usual run can be as fast as ever. It takes many runs: a slow run in 15 is found nearly always with 250 on a side, about half the time with 150.
- A change that only moves time between functions is reported as that.

Functions and lines are named when their change stands out from the noise. In short runs that takes more of them than the verdict: a run of 0.1 s is looked at some 90 times and tells a function's part to
about 3 points on a busy Mac. So `guard` and `bisect` go on for up to 40 pairs, and at most 2 minutes longer, until a function is sure. When none is, none is named as sure. Then the commits between the two versions that touched those lines. `guard` and `bisect` build each version in a temporary git
worktree with hooks off. Your checkout, index and stash aren't touched. Uncommitted changes count, but files git doesn't know don't: `--build` can make them. A commit that doesn't build is left out and listed.

## A program that is running already

`why --on cpu --pid N --for 10` looks at one, and `why --on cpu --window 60:90 --run ...` measures only that part of a long run.

**On a Mac** a process may read another only as root, or when its own binary is signed with the debugger entitlement (`com.apple.security.cs.debugger`), and hardened programs also have to allow it. That is why py-spy
and Python's own `profiling.sampling attach` ask for root here. Apple's `sample` is allowed to look at your own programs without either, so `--pid` uses it. Its price: it sees native functions, so a
Python program shows its interpreter and not its Python lines, and no other user's programs. For Python lines, start the program with `record`.

**On Linux** (not built into `--pid`; what the tools need, from their documentation):

| Way | Needs |
| --- | --- |
| `perf record -p PID`, for user code of your own process | `kernel.perf_event_paranoid` of 2 or less, 2 being the kernel's default; some distributions set it higher. 1 or less for the kernel's part too. `CAP_PERFMON` lifts it |
| reading memory (py-spy, `profiling.sampling attach`) | the right to ptrace. With Yama's `ptrace_scope` of 1 only a parent may, so root, `CAP_SYS_PTRACE`, or 0 there |
| eBPF, over a whole machine (Parca, Pyroscope) | root, or `CAP_BPF` with `CAP_PERFMON` (Linux 5.8) |

This tool changes none of these settings and asks for no rights. Record with those tools, then `history --read`.

Sources: [perf_event_open(2)](https://man7.org/linux/man-pages/man2/perf_event_open.2.html), [Yama](https://www.kernel.org/doc/html/latest/admin-guide/LSM/Yama.html),
[capabilities](https://man7.org/linux/man-pages/man7/capabilities.7.html),
[profiling.sampling](https://docs.python.org/3.15/library/profiling.sampling.html), [py-spy](https://github.com/benfred/py-spy).

## Not covered

Recording on Linux (use `perf` and `--read`); JavaScript lines in a recording; memory and locks over time; a server that collects from a fleet (files are merged by hand).

## Tests

The answers were written first, in [answers.json](../perf/always/planted/answers.json). `perf/always/tests/`: `test_store.py` (`thousands` adds 5000 runs), `test_generated.py` (false alarms and planted
changes, on made-up times with known noise), `test_foreign.py`, and `test_real.py` (real programs, some minutes). The page: `profiler/tests/test_time.py`.
