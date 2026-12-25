# Labels, slow moments and locks

An average hides the one request in 200 that takes ten times as long. Name the part you care about in one line, and the profiler shows how long each one took, which were slow, and what was different in them.

```c
#include "perf_label.h"                 // C and C++: perf/labels/perf_label.h, one file to copy, nothing to link
PERF_SCOPE("request");                  // from here to the end of the block
```
```python
import perf_label as perf               # Python 3.9 and later: perf/labels/perf_label.py
with perf.region("request"): ...
```

Then run it as always, and ask:

| Command | |
| --- | --- |
| `python3 explorer.py why --run ./server` | runs the program (twice, or once with `--once`) and prints the labels and locks with the rest |
| `python3 explorer.py labels [ID]` | every label: times, usual, 90th, 99th, worst, how many were slow and why |
| `python3 explorer.py labels [ID] --label request` | its slow calls: the reasons, with lines, and the slowest one by one |
| `python3 explorer.py locks [ID]` | every lock, who had it and who waited |

Agents have the same as the tools `labels` and `locks`, and `next` lists what is worth changing. On the page they are a section of the answer.

## The lines to add

| | C, C++ (`perf_label.h`) | Python (`perf_label.py`) | Rust (`perf_label.rs`) | Swift (`PerfLabel.swift`) |
| --- | --- | --- | --- | --- |
| a region | `PERF_SCOPE("x")` | `with perf.region("x"):` | `let _r = perf_label::region("x");` | `Perf.region("x") { ... }` |
| with a number, such as a training step | `PERF_STEP("x", i)` | `with perf.step("x", i):` | `let _s = perf_label::step("x", i);` | `Perf.region("x", i) { ... }` |
| each turn of a loop | `PERF_FRAME("x")` | `for i in perf.steps("x", range(n)):` | | |
| every call of a function | | `@perf.labelled` | | |
| begun here, ended elsewhere | `PERF_BEGIN_KEY("x", key)`, `PERF_END_KEY("x", key)` | `perf.begin("x", key)`, `perf.end("x", key)` | | Apple's `OSSignposter` |
| a moment | `PERF_EVENT("x")` | `perf.event("x")` | `perf_label::event("x")` | `Perf.event("x")` |
| a value that changes | `PERF_VALUE("x", v)` | `perf.value("x", v)` | `perf_label::value("x", v)` | `Perf.value("x", v)` |
| a lock's name | `PERF_LOCK_NAME(&lock, "x")` | | | |

A name must stay the same at one place in the code: put what changes into the number. There is room for 4,000 names.

Without the profiler each one is a load and a branch that isn't taken. `PERF_LABELS_OFF` takes them out of a build altogether.

## Labels a program already has

| | How it is read |
| --- | --- |
| NVTX 3 ranges and marks | as they are. NVTX itself asks the library named in `NVTX_INJECTION64_PATH`, which the profiler sets unless you have |
| Apple's signposts (`os_signpost`, `OSSignposter`) | as they are, the program's own only: the system's libraries have thousands |
| PyTorch's `record_function` | as they are. The method is wrapped when PyTorch is loaded |
| Tracy's zones | after a rebuild. Tracy writes its zones into the program itself, so nothing can listen in. Build with `-I perf/labels/tracy`, whose `tracy/Tracy.hpp` has the same macros |

## A function without a label

`python3 explorer.py why --each serve --run ./server` times the calls of `serve` one by one. Nothing is added to the code, and the program isn't built again. The answer has it in the list of labels, with its slow calls and
their reasons. For C, C++, Rust and Swift, and a function that is in the program itself.

It uses the processor's breakpoints: the thread stops for a moment where the function begins and again where it returns. That adds 10 to 20 µs to each call, measured at the start of every run and said in the answer, and more on a busy
Mac. So use it for a function that takes longer than that, up to some thousand times a second; it ends itself after 50,000 calls. Calls of the function inside itself count as one. A call that begins right after another ended can be missed.
A function the compiler put inside its callers can't be found: the answer says so.

## Slow moments

Every call counts in the spread: the counts and totals are exact, and each time falls in a box at most 12.5% wide. **Slow** is longer than the usual by half, by four times the ordinary spread below it, and by 2 µs, whichever is most.

The first 2,000 calls on each thread are kept one by one, then a random share, and the slowest always. For those the profiler knows what they waited for, line by line, their instructions and cycles, which kind of core they were on, and
the page faults of the program meanwhile. Each slow call is held against ordinary ones, part by part. A part that grew enough to make the call slow by itself is a reason, so one call can have two.
Of the slowest ones it also keeps the last things the thread did, from a ring of 2,048. It is written out only when a call was slow, and then at most the last 1,500.

- The 90th needs 20 calls and the 99th needs 100. Under 20 calls, or with fewer than 3 slow ones, it gives the facts of each and claims no reason.
- *Ready, but no core was free* is other programs' doing, or too many threads. It is listed last, and `next` leaves it out.
- *Not known* is said when a region began on one thread and ended on another.
- Page faults are counted for the whole process, so another thread's can be among them.

## Locks

`pthread` mutexes, read-write locks and conditions, `os_unfair_lock`, C++ `std::mutex` and `std::shared_mutex`, Rust's `std::sync`, Swift's and Foundation's locks, and dispatch semaphores. Every wait and every hold is added up exactly.
A lock in the program's own data has the name it has in the code; any other is called by the line that takes it, or by `PERF_LOCK_NAME`.

- **Who had it.** For each wait, the thread that held the lock, the line that took it, and what that thread did meanwhile. When the lock was let go and the next thread wasn't running yet, that time is called handed over. When no
  holder is known, it says so.
- **Opposite orders.** One thread takes A and then B, another B and then A: that can deadlock, even if it never did. Not reported: when a third lock is always held around both, when all are readers, and when one of them was only tried.
- **Python's own lock.** The time threads wait for it is exact. Who had it is sampled: the thread that ran meanwhile, and its line.

## What it can't tell

- Spin locks and locks made by hand from atomics take processor time and look like work.
- Go's locks and channels, and Java's, live inside their runtimes.
- A lock taken by a library of the system for itself is only counted.
- More than 64 regions inside one another on a thread, 32 locks held at once by one, or 1,024 regions with a key open at the same time: the ones above that are left out.
- Locks are seen on this Mac's processor. Labels from other hardware come in the same shape through its own backend ([FORMAT.md](../perf/FORMAT.md)).

## What it costs, and how well it does

**Not measured on a quiet Mac yet.** These commands measure it, and this section gets the numbers when that is done:

| Command | |
| --- | --- |
| `python3 perf/whole/check_moments.py --cost` | one label and one free lock, with and without the profiler, and how much longer four whole programs take |
| `python3 perf/whole/check_moments.py` | the planted programs it was built with |
| `python3 perf/whole/check_moments.py --held-out` | planted programs that were kept away until the code was finished |

What the design costs is known: a label or a lock is written down only in part. All are added up in tables that stay the same size, and single ones are kept as said under [Slow moments](#slow-moments), so a million labels take under a megabyte of
the log. A program that does little else than take a free lock pays the most, because each time is noted twice. `PERF_WHOLE_MOMENTS=0` in the environment turns labels and held locks off.

## Not tried

- PyTorch itself and NVIDIA's own NVTX header: the tests use stand-ins that make the same calls. Tracy's own library: only the macros here.
- Labels and locks on Linux and on other hardware. The records have a place for them, and those backends don't fill it.
