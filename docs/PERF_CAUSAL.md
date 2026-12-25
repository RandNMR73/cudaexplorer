# What would I gain?

`why` says where the time of a program goes. That isn't yet what you would save. When several threads work at once, a line can take half of all the time and
nobody waits for it: making it faster changes nothing. These commands answer by experiment. macOS on Apple silicon only so far.

    python3 explorer.py causal --repeat --run ./program ARGS                          which line, made faster, shortens the run, and by how much
    python3 explorer.py causal --goal rate --at NAME --repeat --run ./program         the time for each visit to a mark in the code
    python3 explorer.py causal --goal latency --at NAME --repeat --run ./program      the time from the begin of a region to its end
    python3 explorer.py scaling --threads 1..8 --repeat --run ./program {n}           what more threads give, and what stops them
    python3 explorer.py scaling --size 1000..64000 --repeat --run ./program {n}       how time and memory grow, and which function grows fastest
    python3 explorer.py sweep block=16..4096 --repeat --run ./program --block {block} any setting: the best value, and where the curve bends
    python3 explorer.py experiments [ID]                                              the saved ones

They run the program many times, so `--repeat` has to be there. Without it the number of runs is told and nothing is run. Agents have the same as the tools
`what_if` and `sweep`. The page `/profile/` shows saved experiments in its tab "What if"; it doesn't start them. `next` uses a causal experiment by itself
when it was made with the same command, folder and program file as the answer: its gains then decide the order. One made on a busy Mac is shown and
doesn't change the order.

Build with `-g` (Rust: `debug = 1`), or lines can't be told apart. Use a run of a tenth of a second or more.

## A faster line, by holding everyone else

Nobody can make a line faster by wishing. But if all the other threads stop for half as long as the line runs, then, seen from them, the line ran twice as fast.
Take the held time off the clock and you have the run as it would be with that line 50% faster. This idea, called causal profiling, is from
Coz: Charlie Curtsinger and Emery D. Berger, "Coz: Finding Code that Counts with Causal Profiling", SOSP 2015, https://github.com/plasma-umass/coz
(BSD 2-clause licence). The code here is our own; the method, the form of the `_coz_get_counter` marks and the use of Little's law follow theirs.

What has to be right, and what is done about it (`perf/whole/causal.c`):

| | |
|---|---|
| Sampling | A thread of ours looks about every millisecond. Each look counts for the time since the one before, less the time held. |
| Holding | A thread is held with `thread_suspend`, not by a signal, so the program's own calls aren't interrupted. |
| A thread that waits for another | It isn't held again for what the other one was already held for: who wakes it hands over its account. |
| A thread that waits for a clock, a disk or a network | It pays in full afterwards, because that wait didn't get shorter. |
| All threads owe the same | Nobody is held: the clock is moved instead. |
| Order | Every line at every speed runs once in each block, with two runs without any change, all mixed. A gain is taken inside its block, so a slow drift of the Mac is in both sides. |
| Other programs | A run in which threads stood ready without a core, or ran on the efficient cores, clearly more than in the calmest run of the same kind is made again, up to three times in all, and the calmest is kept. It goes by the kernel's counts and never by how long the run took. |
| Range | Student's t over the blocks for `total`; drawing the experiments again 400 times (bootstrap) for `rate` and `latency`. It holds the true value 9 times in 10 if runs scatter as noise does. |

"Time spent misleads" (`agrees: false`) means that the line's share of the time, times how much faster it was made, lies outside the measured range by more than a
quarter and one point.

### Marks

For `rate` and `latency` the program says where something is finished, or begins and ends. The labels of `perf/labels` work as they are: an event, a frame and the end of
a region count as progress, begin and end give latency. So do the marks of Coz's `coz.h`. Latency is not timed: it is the average number inside divided
by how many come in a second (Little's law), so it holds for a steady stream and not for a single visit.

### What it can't do

- It can't show what a real change does to memory. Less data fetched, or lines that cores no longer share, can gain more than it says.
- A thread that spins on a flag, a pipe between threads, and Swift's async tasks aren't seen as one thread waking another. Lines there can come out wrong.
- Waits aren't tried: no line that runs can shorten a sleep or a disk. The share of such time is told.
- Only the first process is tried. Its children run untouched.
- Apple's own programs and those signed as hardened don't take the library. The command says so.
- With more ready threads than cores, or on a busy Mac, a held thread gives its core away and gains can come out too large. The answer says when that was so.

### Python

A Python line can't be tried. It runs inside the interpreter, and because of Python's global lock one thread at a time does. With one thread the plain answer
is already right: a line can save what it takes. With threads the same holds for the time they compute, not for the time they wait. `scaling` and `sweep` work
for Python, also with several processes, and will show that threads which only compute don't help. Lines of your own C, C++ or Rust extension can be tried.

## Threads: what stops it

n threads for T seconds are n x T thread-seconds. One thread's processor time is the useful part; `lost` says where the rest went, and the parts add up to 1:

| id | what | from |
|---|---|---|
| `serial` | one thread had something to do and the others not. The line is named | sampled |
| `lock` | threads in line for a lock. The line is named | sampled |
| `waiting` | some threads had no work while others did | sampled |
| `outside` | no thread ran: a clock, a disk, another program | sampled |
| `launch` | starting the program | measured |
| `extra_work` | more instructions than one thread needed | measured |
| `slower_work` | the same instructions took longer: memory shared by all cores, or lines that cores take from each other | measured |
| `slow_cores` | time on efficient cores, by how much slower they were in this run | measured |
| `no_core` | ready, and no core was free | measured |
| `unexplained` | what the watched run and the plain ones don't agree on | |

`slower_work` doesn't say which of its two reasons it is: that needs hardware counters. `python3 explorer.py memory FILE:FUNCTION` shows lines two threads both write.
macOS doesn't let a program be tied to a core. Beyond the number of fast cores, part of a bend is the Mac's and not the program's; the answer says so.

The law is the Universal Scalability Law (Neil Gunther): speed-up(n) = n / (1 + serial (n - 1) + crosstalk n (n - 1)). It is modelled, needs four points, is
fitted over the fast cores only, and no best number beyond twice the largest one tried is told.

## Size: quadratic by accident

Cost is fitted as fixed + b x n^power, with every power that fits not clearly worse as its range. It needs four sizes, the largest at least four times the smallest.
Instructions are the surest: a busy Mac hardly changes them. A power can't tell n from n log n. A whole program is a mix, so look at the functions: one whose range
begins at 1.5 or more is called steep, even when it is still a small part of the time. What it takes at ten times the largest size is modelled.

## Any setting: where the curve bends

Two straight pieces, on logarithmic axes, must fit clearly better than one. That needs six values. The counts on both sides say what changed: more instructions,
more cycles for each instruction, more time in the operating system, or more waiting. A cache is named only when the memory in use passes its size there. The program's
whole memory is a poor guess of what its loop works on, so say how many bytes one unit of the setting is with `--bytes`.

## What is saved

`experiments/ID.json` beside the records: `{format, id, when, kind, request {command, folder}, program_sha256, result}`. For `causal` the result has `goal`, `rows` (each with
`file`, `line`, `function`, `time`, `curve` of `{faster, gain {value, low, high, samples}, promised}`, `rank`, `time_rank`, `verdict`, `agrees`), `baseline`, `answer`,
`reliable`, `caveats`. For the others it is a curve:

    {"over": "threads" | "size" | "setting", "name", "work": "fixed" | "per_n",
     "points": [{"n", "seconds": {"value", "low", "high", "samples", "source"}, "speedup", "efficiency", "lost": [{"id", "share", "source", "evidence", "where"}]}],
     "fit": {"law": "usl", "serial", "crosstalk", "best_n", ...} | {"law": "power", "instructions", "seconds", "bytes"} | null, "stops", "grows", "bend"}

Other tools with a number of something on one axis can use the same shape: `fit_usl(ns, seconds)`, `fit_power` and `bend` in `perf/whole/scaling.py` are plain functions of numbers.

## Is it right?

`perf/whole/planted_gains` holds programs with a known answer: a pipeline whose hottest line nobody waits for, a lock held too long, a serial part, one thread,
false sharing, and a loop that is quadratic by accident. What each must show was worked out by hand and written down before the first run.
`python3 perf/whole/check_gains.py` runs the experiments, then really makes the lines faster (`-DFASTER_name=50`), times both versions, and prints every hit and miss; `--scaling` does the same for threads and sizes.
Run it on a calm Mac. `perf/tests/test_gains.py` checks everything that doesn't depend on time.
