# Whole programs on this Mac

`python3 explorer.py why --on cpu --run COMMAND...` runs a program as you would, in any language, and says where its time went from start to end:
the program's own work, the operating system, the network, the disk, locks, timers and start-up. Nothing in the program is changed. It needs a Mac with
an Apple chip and clang, and no admin rights. `--json` gives an agent the whole record ([format](../perf/FORMAT.md)).

| Command | |
| --- | --- |
| `... why --on cpu --run python3 train.py` | the answer from the watching library. About three times the program's own time, and a few seconds |
| `... why --on cpu --target recorded --run ./server --once` | adds the kernel's own recording: every switch, interrupt, move between cores and page fault, each with its time. Needs the full Xcode, takes much longer, and only one recording can run on a Mac at a time. If it can't be made the answer comes without it and says so |

## How the time is accounted for

The program runs twice: once with nothing added, which gives the time, and once with a small library in it ([watch.c](../perf/whole/watch.c)), which gives the shares.

1. The library times every call that can wait, notes who woke whom, sums the small calls, and looks every 2 ms at each running thread's stack and processor time.
   It follows the program into every process it starts.
2. The **critical path** is walked from the end back to the start ([path.py](../perf/whole/path.py)). Where a thread waited for another thread or process, the
   path goes to whoever ended the wait. Where it waited for a clock, a disk or another machine, the wait is the time. The pieces add up to the wall time.
3. The parts of the path where a thread ran are split by what its samples and call counts show. What nothing shows is `unexplained`.

So a lock held during a request is `network`, not `sync`; a queue whose worker sleeps is `waiting`; and a slow request behind useful work is in the table of
calls with its time, but holds nothing up.

| On the path | Cause |
| --- | --- |
| running its own machine code | `compute`. Why a line of it is slow is for `why FILE:FUNCTION` |
| running the Python interpreter or V8, importing, allocating memory, collecting garbage, logging, this profiler | `overhead` |
| in the kernel: system calls that don't wait, page faults, interrupts; ready without a core; woken late; a timer that came late | `system` |
| a process or thread being started, libraries being loaded, the interpreter's own start | `launch` |
| a socket or a name | `network`. The trip and the other machine's work can't be told apart from one side |
| a file or the disk | `storage` |
| a sleep, a person, another program that can't be looked into | `waiting` |
| a lock or signal when nobody is seen to end the wait | `sync` |

## What this Mac allows without admin rights

Tried on macOS 15.8.1 with Xcode 16.1, 2026-12-23.

| Way | Gives | Doesn't |
| --- | --- | --- |
| `xctrace`, Thread State Trace | every stretch of running, interrupted, pushed off, ready and blocked, with the core, for each thread | who woke a thread; the threads of child processes |
| `xctrace`, Virtual Memory Trace | every page fault with its kind, address and time, page-ins from the disk included | |
| `xctrace`, System Call Trace | every system call by name, with time, arguments and result. A row is about 400 bytes, so a million calls are too many to read: not used | |
| `xctrace`, the three together | they work in one recording, also in an instrument of our own | the System Trace template failed once with `trace_bufinit: Operation not permitted`; not tried again |
| `xctrace`, Network Connections, dyld Activity, Time Profiler, Thermal State | a recording with tables of their own; not used here, because the library already gives it | the Network template reported an error (`No kdebug trigger exists`) |
| `xctrace`, Disk I/O Latency and Filesystem Activity | nothing | they never finish without admin rights. Stop them by hand |
| a library through `DYLD_INSERT_LIBRARIES` | calls, their time, arguments, stacks and who woke whom, in C, C++, Rust, Swift, Go, Python and Node programs | Apple's own programs (`/bin/sh`, `/usr/bin/python3` started by that name) and hardened ones drop it |
| `proc_pid_rusage`, also just after a program ended | processor time, time on fast and on efficient cores, cycles, **time spent ready without a core**, bytes to and from the disk | which thread |
| `getrusage` | page faults, switches it chose and switches forced on it | |
| `task_info`, `thread_info` from inside | system calls, faults, copied pages, unpacked pages; each thread's processor time and state | |

A recording names other programs that ran meanwhile. It stays in a temporary folder, only the rows of the started process are read, and it is deleted.

## Every overhead, and whether it is seen

The same list, with this run's counts and times, is in every answer under "Overhead, one by one" and in `overheads` for agents.

| Overhead | Plain answer | With `--target recorded` |
| --- | --- | --- |
| System calls, by name | seen: every call through the C library, counted and timed, with the line | the same |
| Page faults: first touch, copy on write, already in memory | counted; time estimated from samples | each one timed, by kind (up to 60,000 faults) |
| Page faults read from the disk | counted | each one timed |
| Memory compression and swap | pages unpacked for the program are counted; time unseen | the time too, as a kind of page fault |
| Context switches, chosen and forced | counted. The time of a switch alone is unseen | the same |
| Waiting for a free core | total measured by the kernel; where on the path is estimated | measured, moment by moment |
| Moves between cores, fast to efficient | unseen; time on each kind of core is measured | seen. What the cold caches then cost is unseen |
| Wake-up delay | seen, for waits on the path | seen |
| Interrupts | unseen | seen, while the program's threads were on a core |
| Timers that came late | seen | seen |
| Clock and heat | average clock of the fast cores, and macOS's word for heat right after the run | the same |
| Process and thread start, loading libraries | seen; loading after the start is estimated | the same |
| Memory allocation | every call counted, one in 61 timed | the same |
| Garbage collection | estimated from function names: Python, Go, V8 | the same |
| Python's interpreter lock | seen | the same |
| Logging | seen, through macOS's log; prints are writes | the same |
| Code signing checks | unseen: in the kernel and another process, inside the start of a process | the same |
| Single requests to the disk | unseen: the instruments for them never finish without admin rights | the same |
| Calls that enter the kernel without the C library | unseen, only in the total | the same |
| This profiler | seen: the run with nothing added against the watched one | the same |

## What it doesn't do yet

- JavaScript has no line numbers and no names of functions made while running. Python lines work for 3.9, 3.11 and 3.13 to 3.15.
- An optimised loop can be given to the first line of its function, when the compiler says so of its constants. `why FILE:FUNCTION` looks inside the loop.
- A network wait is one number: the trip, the other machine and its queue can't be told apart from this side.
- Apple's own and hardened programs give only totals.
- Every share comes from one watched run. On a busy Mac run it again before you act on a small one.

## How well it does

RESULTS
