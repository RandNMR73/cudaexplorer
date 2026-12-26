# Whole programs on this Mac

`python3 explorer.py why --run COMMAND...`, or `why train.py` for a Python file, runs a program as you would, in any language, and says where its time went from start to end:
the program's own work, the operating system, the network, the disk, locks, timers and start-up. Nothing in the program is changed. It needs a Mac with
an Apple chip and clang, and no admin rights. `--json` gives an agent the whole record ([format](../perf/FORMAT.md)).

**It runs your program twice.** Anything the program sends, writes, deletes or charges for happens twice. Put `--once` before `--run` for such a program, and an agent
should do so whenever it doesn't know.

| Command | |
| --- | --- |
| `... why --run python3 train.py` | the answer from the watching library. About three times the program's own time, and a few seconds |
| `... why --target recorded --run ./server` | adds the kernel's own recording: every switch, interrupt, move between cores and page fault, each with its time. Needs the full Xcode, takes much longer, and only one recording can run on a Mac at a time. If it can't be made the answer comes without it and says so. If it fails halfway the program is run a third time |
| `... why --once --run ./deploy` | starts the program one time, watched. How long it takes with nothing added is then unknown, so the time given includes this profiler's own cost. The rest of the answer is the same, but `compare` won't set it against an answer from two runs. Not with `--target recorded` |
| `... why --on cpu --window 60:90 --run ./server` | only the seconds 60 to 90 after the start. Until then the watching library sleeps; memory isn't followed. `--stop-after` ends the program at the end of the window |
| `... why --on cpu --pid N --for 10` | a program that is running already, through Apple's `sample`: native functions only ([why](PERF_ALWAYS.md#a-program-that-is-running-already)) |

To keep a light recorder in a program for hours and compare versions: [PERF_ALWAYS.md](PERF_ALWAYS.md).

With several threads, time spent isn't time you would save: [PERF_CAUSAL.md](PERF_CAUSAL.md) finds that out by experiment.

## The page

`python3 explorer.py` starts the explorers; **Profiler** (`/profile/`) is the first. Every saved answer opens there, from its biggest bottleneck down to a line and its source.
Each level adds up to the one above it: the causes to the whole run, the parts to their cause. Operating system, network, disk, locks, timers, start-up and this profiler always
have a line, also at zero.

The page opens on the form that runs a program, with the earlier answers beside it. **Run a program...** brings it back. Type a command, or the name of a Python file; for a C or C++ file, or one function of it (`sum.c:dot n=1000000`), it
is built and looked into as `why FILE` does. Give the folder too (the one of the answer on screen, until you change it); the page shows the program it found, the exact words and how often it will run (once, unless you
choose otherwise) before Run can be clicked. **Stop** ends what the page started and its children, nothing else. Closing the explorer does the same.

- No shell reads the command: `|`, `>` and `&&` are refused, and `*` or `$HOME` reach the program as they are. Put such a line in a script.
- Hardware that costs money isn't started from the page. It shows the command for a terminal, which asks first.
- Only a click on Run starts anything: no link, no address, no saved answer. The server takes the call only from its own page (Host, Origin and the page's key), and only from the user
  who started the explorer. Another user of this Mac gets no page and no key, so can't read the answers either.
- The page asks macOS (`lsof`) whose connection it is. When the Mac is too busy to answer within ten seconds, the page says so and asks for a reload; it never opens unchecked.
- What the program prints is kept in memory, the last 200 lines, until the next run. The answer, with the command in it, is kept in `~/.cache/kernel-explorer/records`.

**Why is this line slow?** stands beside a hot line of C or C++. It asks the CPU profiler about that line's function ([PERF_CPU.md](PERF_CPU.md)) and opens the answer. The page first
shows what that does: the file is built by itself and the function called again and again, or, for a line in `main`, the file run three or four times. That happens without your
program's arguments, and it can't use the network, read your home folder or write outside a temporary folder. The profiler makes up small arguments, which hide what memory costs, so give the size
your program works on (`n=1000000`) if you know it. The function and the file come from the saved answer, never from the click.

**Look closer** lists the views that say more about the chosen cause: a loop cycle by cycle, the caches, and what other hardware offers. The ones a page here can open have a button, the
others their command.

**Since the version before** holds an answer against the newest one the same command gave in the same folder before its code changed, and only when both ran the same way (once, or
twice). When the code hasn't changed it shows the run before, and calls the difference noise. One run on each side can't tell a change from noise, and it says so. With two or more
on each side it says faster or slower only when the slowest of one side beats the fastest of the other.

**What to try** puts doing less before doing it faster. For Python, [less.py](../perf/whole/less.py) reads the hot line for a search through a list with `in` inside a loop, text that grows
with `+=`, `pop(0)` or `insert(0, ...)`, and sorting again each time round a loop. What the source can't prove, such as whether a name holds a list, is said as an if.
Doing it has to leave the program's results as they are: a list that grows in the loop gets a set beside it that grows too, and where the source shows that
the change would alter a result, nothing is said. A test applies each piece of advice to a small program and compares what both return.

`profiler/profile_view.py` works out what is shown, `profile_run.py` starts and stops programs, `profile_api.py` has the calls. `python3 profiler/tests/test_profile.py` tests
the sums, what isn't known, and who may start a program.

## Copies nobody meant to make

A slice of `bytes`, a `vector` passed by value or a buffer that grows step by step copies memory, and nothing in the source says so. Every call of `memcpy` and `memmove` for 4 KB or more is counted, timed and
charged to your line that led to it, in C, C++, Rust, Swift and Python alike. The overhead **copying from memory to memory** has the total and the largest lines, `flame --width copied` the paths, and a line whose copies
take 3% of the run or more gets advice. Whether a copy was meant, only you know. Not seen: a loop of your own that copies, a small copy the compiler wrote out in place, NumPy's own loops (a conversion to
another type, or a stride), and copies inside macOS's libraries.

## Memory, and flame graphs

Every answer has them: `python3 explorer.py flame [ID]` prints the largest paths, the agents' tool is `flame`, and the page draws them under **Memory and time by path of calls**.

| `--width` | A box is as wide as |
| --- | --- |
| `peak` | the memory held at the moment the program held most |
| `end` | the memory still held at exit. That may be a leak, or something in use to the end |
| `bytes`, `count` | everything allocated over the run, also what was freed at once: churn |
| `time` | the time from start to end that went there, waiting included. It adds up to the wall time |
| `busy` | processor time over all threads |
| `copied` | bytes copied from memory to memory by `memcpy` and `memmove`, in copies of 4 KB or more |

`--by line` adds up by the line of yours that asked, `--by function` by every function on the way, `--at SECONDS` shows another moment, `--against ID` what changed since an earlier run of the same command.
`--fold NAME` charges a library's part to whoever called it, so that your own functions show all they cost: `library` for all of them, `system` for macOS, or part of a library's name. Totals stay the
same. `--hide FUNCTION` leaves out every path through a function; the answer says how much that was, and the total and shares are without it. Neither changes what is saved.
On the page: click a box to zoom in, click a moment in the graph over time to see what held the memory then, **Upside down** starts from the calls that allocate, and **Table** has the same numbers.

**How it is known.** The library hears of every `malloc` and `free` and every mapping, through macOS's own hooks, and counts them exactly. It keeps the calls of a sample: a block is taken with a chance that grows
with its size, one for every 16 KB on average at first, and rarer after many samples. Each sample then stands for the blocks that weren't taken, so the sizes add up to the truth on average, and every
number has its error: the true one is within it 19 times in 20. A block much larger than 16 KB is always taken and exact. Python's own small-block allocator is followed the same way, so a float in a list is seen and not only the arena it lies in.

**What the total is made of.** The total is the program's *footprint*, macOS's own count: what the program wrote to and hasn't given back, compressed or not. At each new height, the library asks the kernel for every region of the
process, so memory that isn't from `malloc` has a part of its own: mappings, thread stacks, the libraries' data, graphics memory, what an allocator keeps free, and this profiler. What is
left is **unexplained**, and is shown. Files a program only reads are in *resident* and not in the footprint. Memory that was asked for and never touched is named and takes nothing.

| Program in | Covered |
| --- | --- |
| C, C++, Rust, Swift | everything through `malloc`, `new` and mappings |
| Python 3.11, 3.13 to 3.15 | objects and NumPy's buffers, down to the Python line. Not tried: 3.9, 3.12 and builds without the interpreter lock |
| Go | what is held and what was allocated, from Go's own heap sampler, which is switched on for the run. Held includes garbage not collected yet. Not for a stripped program, or one that sets its own rate |
| JavaScript in Node | what is held, from V8's own sampler, by function: a line is where the function begins. Not what was allocated and dropped, nor worker threads. A `Buffer`'s bytes are counted, without the line. Each look makes V8 collect its garbage first; that pause is counted as this profiler's |
| Java | not covered: no Java here to try it with. Its heap shows as mapped memory without lines |
| Memory on a graphics card, or in another process | not covered. Only what the kernel counts for this process |

At most 48 calls of a stack are kept, the innermost ones; a longer one says so. A peak shorter than two milliseconds can be missed: when the kernel's own highest count is more than 5% above, the answer says that.
After a fork, what the two processes share counts for the parent, and the child has what it wrote since. `PERF_WHOLE_MEMORY=0` in the environment leaves memory out.

**What it costs**, on a busy Mac (load 19 to 24), processor time, the middle of seven runs each:

| Program | Alone | Watched, without memory | Watched, with memory |
| --- | --- | --- | --- |
| 20 million `malloc` and `free` of 64 bytes and nothing else | 467 ms | 852 ms | 1,063 ms |
| 2 million blocks of 4 KB, each used for a quarter of a microsecond | 2,080 ms | 2,030 ms | 1,929 ms: no difference that can be told from noise |
| Python that builds, writes and parses 60,000 rows | 210 ms | 243 ms | 327 ms |

So the worst case is about 10 ns for each block, and Python, which makes many small objects, pays most: a third more. The wall time in an answer is from the run without any of this, except with `--once`.

**How well it does.** Nine C programs with a known peak, leak, churn, mapping, two threads, a free in another thread, `realloc`, a fork and memory never touched, and one or more in Python, NumPy, C++, Rust, Swift, Go and
Node (`perf/whole/tests/test_memory.py`), their answers written first. On the first run 7 checks failed, in 5 of the 15 tests. **Faults of the profiler:** a forked child wrote into its parent's log, so the parent's end was lost;
the pages a child shares were counted for both; Rust's newer coded names were not read. A later run found one more: pages that `malloc` gives back were taken off twice, which left up to 7 MB unexplained at exit. **Faults of the tests:** the compiler had left out `malloc` where the block wasn't used, or jumped to the last call, so its function wasn't there;
one Python program held two blocks at the peak and the answer said one; and `realloc` moves its block in some runs and not in others, so one program's peak is 34 or 51 MB without any profiler. After that all pass, three times in a row.
The sampling is right on average and its error is honest: over 24 runs, 10 MB in small blocks came out as 1.002 of the truth (give or take 0.009), and the misses spread 1.07 times as wide as the stated error says.
Apple's own tools say the same of the program that holds 60 MB, maps 30 MB and has 200,000 small blocks: `footprint` 60, 30 and 22 MB of 114, `heap` 200,000 blocks of 112 bytes (100 were asked for; the rest is `malloc`'s own here).

## How the time is accounted for

The program runs twice: once with nothing added, which gives the time, and once with a small library in it ([watch.c](../perf/whole/watch.c)), which gives the shares. With `--once` the second run gives both.

1. The library times every call that can wait, notes who woke whom, sums the small calls, and looks every 2 ms at each running thread's stack and processor time.
   It follows the program into every process it starts.
2. The **critical path** is walked from the end back to the start ([path.py](../perf/whole/path.py)). Where a thread waited for another thread or process, the
   path goes to whoever ended the wait. Where it waited for a clock, a disk or another machine, the wait is the time. The pieces add up to the wall time.
3. The parts of the path where a thread ran are split by what its samples and call counts show. What nothing shows is `unexplained`.

So a lock held during a request is `network`, not `sync`; a queue whose worker sleeps is `waiting`; and a slow request behind useful work is in the table of
calls with its time, but holds nothing up.

**In Node** a small script is loaded before the program ([watch.cjs](../perf/whole/watch.cjs), through `NODE_OPTIONS`, which the program can see). V8's own profiler says which line ran, every
2 ms, and the script notes which line asked for the timer or the answer that ended each wait. **In Go** one thread waits for all goroutines. When it is woken for a connection, the
library reads the waiting goroutine's stack from the program's memory; for a request through `net/http`, which reads in a goroutine of its own, it takes the one that was waiting for a
reply, and gives no line when that could be several. Functions and lines come from the table Go keeps for its own stack traces ([golines.py](../perf/whole/golines.py)).

| On the path | Cause |
| --- | --- |
| running its own machine code | `compute`. Why a line of it is slow isn't said here |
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
| A network trip apart from the other machine's time | unseen. The one round-trip time macOS gives without admin rights runs until the other side confirms, which often travels with its answer: here it read 33 and 111 ms for a server on this Mac that took 30 and 100 ms. Opening a connection is timed on its own, and is about one trip | the same |
| This profiler | estimated: its part of the watched run, from samples and from what loading it costs a program that does nothing. The two whole times are given beside it | the same |

## Energy

The total is `ri_energy_nj` of `proc_pid_rusage`: macOS's own estimate for the processor cores, without the memory chips and the Mac's idle power. For the split, the library reads each thread's count
at every sample (`proc_pidinfo`, 2 to 5 microseconds), so what a thread used since the look before belongs to the line it was at. A line gets a number from 25 samples on. No price model is needed for that;
the error comes from the sampling and is given with each line. A run too short for it gets the total only and says so.

IOReport's channels give the whole Mac's cores, memory and GPU during the run without admin rights. They include every other program, so they stand in `energy.parts` with `shared: true` and are never
added to the program's own number.

## What it doesn't do yet

- JavaScript: worker threads have no lines, a caller further out is given the first line of its function, and packages in `node_modules` are passed over for the line that used them. A program
  that ends by a signal leaves no lines. Tried with Node 26.
- Go: waits need the layout of Go 1.27, the only one tried; stripped programs have no lines. Waiting on a channel or a lock between goroutines isn't named by itself.
- Python lines work for 3.9, 3.11 and 3.13 to 3.15.
- An optimised loop can be given to the first line of its function, when the compiler says so of its constants.
- A network wait is one number: the trip, the other machine and its queue can't be told apart from this side without admin rights.
- Apple's own and hardened programs give only totals.
- Every share comes from one watched run. On a busy Mac run it again before you act on a small one.

## How well it does

Planted programs whose delay is known, in C, Rust, Python, Go and JavaScript, all on 127.0.0.1 (`perf/whole/planted`). `python3 perf/whole/check.py` runs those
used while building it, `--held-out` the others, `--cost` measures the slowdown. Without the kernel's recording, on a busy Mac, one run each, commit bc6e4be.

**Held out**: written and committed before the profiler existed, this was their first run. Cause 15 of 16, named part 15 of 16, line 13 of 16.

| Program | What it does | Cause wanted | Cause given | Named part | Line | Unexplained | Load |
| --- | --- | --- | --- | --- | --- | --- | --- |
| `tail.rs` | one answer in 100 takes a second | network | network, hit | hit | hit | 0% | 11.8 |
| `reconnect.c` | 15 ms before the server talks to each new connection | network | network, hit | hit | hit | 0% | 11.8 |
| `lookup.c` | 8 name look-ups of 120 ms | network | none, miss | miss | hit | 98% | 11.4 |
| `journal.rs` | 90 small files forced to disk | storage | storage, hit | hit | hit | 0% | 11.4 |
| `cow.c` | copy on write in a child the parent waits for | system | system, hit | hit | hit | 0% | 10.8 |
| `bytes.rs` | 2.3 million one-byte reads from memory | system | system, hit | hit | hit | 0% | 10.8 |
| `ferry.c` | 80,000 round trips between two processes | system | system, hit | hit | hit | 0% | 10.4 |
| `helpers.c` | 150 forks and execs | launch | launch, hit | hit | hit | 2% | 10.1 |
| `words.rs` | 30 million short-lived strings | overhead | overhead, hit | hit | hit | 0% | 10.1 |
| `paced.rs` | 45 pauses of 20 ms | waiting | waiting, hit | hit | hit | 0% | 9.5 |
| `ledger.py` | 80 transactions | storage | storage, hit | hit | hit | 0% | 9.5 |
| `handoff.py` | a queue, a worker, and 8 answers of 80 ms | network | network, hit | hit | hit | 0% | 9.8 |
| `heartbeat.rs` | healthy: slow requests that nobody waits for | compute | compute, hit | hit | miss | 0% | 10.0 |
| `digest.py` | healthy: C code called from Python | compute | compute, hit | hit | hit | 0% | 10.0 |
| `ask.go` | 10 answers of 70 ms, from Go | network | network, hit | hit | miss | 0% | 12.1 |
| `ask.js` | 10 answers of 70 ms, from Node | network | network, hit | hit | miss | 0% | 11.6 |

`lookup.c` waits in a call the library didn't time, so it was left unexplained instead of blamed on something. That call is timed since, and the program is no longer
held out. The other misses are lines: JavaScript lines weren't read then, and Go waits for the network in its
own scheduler, where which goroutine asked wasn't seen. Both are now. The loop in `heartbeat.rs` was given its first line, 16, where 17 to 20 were wanted.

**The same 16 again, on the finished code** (commit 1c77bcc, 2026-12-23, one run each). They are tuned programs now: `lookup.c`, `ask.go` and `ask.js` were fixed by looking at
their misses, so this shows that nothing broke, not how well it does on a program it hasn't met. Cause 16 of 16, named part 16 of 16, line 15 of 16.

| Program | Cause wanted | Cause given | Named part | Line | Unexplained | Load |
| --- | --- | --- | --- | --- | --- | --- |
| `tail.rs` | network | network, hit | hit | hit | 0% | 13.0 |
| `reconnect.c` | network | network, hit | hit | hit | 0% | 12.4 |
| `lookup.c` | network | network, hit | hit | hit | 0% | 12.4 |
| `journal.rs` | storage | storage, hit | hit | hit | 0% | 11.8 |
| `cow.c` | system | system, hit | hit | hit | 0% | 11.4 |
| `bytes.rs` | system | system, hit | hit | hit | 0% | 11.4 |
| `ferry.c` | system | system, hit | hit | hit | 0% | 11.4 |
| `helpers.c` | launch | launch, hit | hit | hit | 2% | 10.9 |
| `words.rs` | overhead | overhead, hit | hit | hit | 0% | 10.7 |
| `paced.rs` | waiting | waiting, hit | hit | hit | 0% | 10.0 |
| `ledger.py` | storage | storage, hit | hit | hit | 0% | 10.0 |
| `handoff.py` | network | network, hit | hit | hit | 0% | 9.4 |
| `heartbeat.rs` | compute | compute, hit | hit | miss, heartbeat.rs:16 | 0% | 9.1 |
| `digest.py` | compute | compute, hit | hit | hit | 0% | 8.9 |
| `ask.go` | network | network, hit | hit | hit | 1% | 11.5 |
| `ask.js` | network | network, hit | hit | hit | 0% | 10.9 |

The programs used while building it were run again on the same code, with two new ones: `asks.js` (a calculation behind three answers) and `asks.go` (answers asked for by
goroutines). Cause 16 of 16, named part 16 of 16, line 15 of 16, loads 8.4 to 11.2. The missed line is `sum.c` again.

**Used while building**: cause 14 of 14, named part 14 of 14, line 13 of 14 in the last full run. One part was renamed to match what its case expected.

| Program | What it does | Cause wanted | Cause given | Named part | Line | Unexplained | Load |
| --- | --- | --- | --- | --- | --- | --- | --- |
| `slow_answer.py` | 50 ms for each of 12 answers | network | network, hit | hit | hit | 0% | 17.0 |
| `one_by_one.c` | 250 round trips of 2 ms | network | network, hit | hit | hit | 0% | 17.0 |
| `sync_lines.c` | 150 forced writes | storage | storage, hit | hit | hit | 0% | 16.2 |
| `touch.c` | 3 GB of first touches | system | system, hit | hit | hit | 0% | 16.2 |
| `tiny_calls.c` | 4 million one-byte writes that never wait | system | system, hit | hit | hit | 0% | 16.2 |
| `crowd.c` | 48 threads on 8 cores: ready, but no core | system | system, hit | hit | hit | 0% | 15.4 |
| `sleeper.py` | 30 pauses of 30 ms | waiting | waiting, hit | hit | hit | 0% | 15.3 |
| `held_lock.py` | a lock held over a request: the network, not the lock | network | network, hit | hit | hit | 0% | 15.3 |
| `churn.c` | 25 million malloc and free pairs | overhead | overhead, hit | hit | hit | 0% | 14.9 |
| `sum.c` | healthy | compute | compute, hit | hit | miss | 0% | 14.9 |
| `behind.py` | healthy: the 500 ms request is hidden behind work | compute | compute, hit | hit | hit | 0% | 14.0 |
| `spawn.py` | 120 processes that do nothing | launch | launch, hit | hit | hit | 3% | 13.2 |
| `turns.c` | 200,000 hand-overs between two threads | system | system, hit | hit | hit | 0% | 13.2 |
| `two_threads.py` | pure Python; the interpreter's lock must be listed | overhead | overhead, hit | hit | hit | 0% | 12.4 |

**Its own cost**, five pairs with and without the library, in turn. The time with nothing added is always the one reported.

| Program | Alone | Watched, times as long (lowest to highest pair) | Load |
| --- | --- | --- | --- |
| `sum.c` | 0.972 s | 1.006 (0.916 to 1.022) | 10.8 |
| `tiny_calls.c` | 1.295 s | 1.055 (1.028 to 1.261) | 9.7 |
| `turns.c` | 0.268 s | 1.488 (1.223 to 2.736) | 8.6 |
| `churn.c` | 2.039 s | 1.171 (1.118 to 1.301) | 8.6 |
| `spawn.py` | 0.241 s | 1.411 (1.126 to 1.527) | 37.9 |
| `slow_answer.py` | 0.723 s | 1.080 (1.064 to 1.466) | 35.1 |
| `two_threads.py` | 0.992 s | 0.996 (0.898 to 1.043) | 36.7 |
| `crowd.c` | 0.956 s | 0.974 (0.882 to 1.142) | 31.4 |

Measured again with the JavaScript and Go lines in it (commit 1c77bcc):

| Program | Alone | Watched, times as long (lowest to highest pair) | Load |
| --- | --- | --- | --- |
| `sum.c` | 1.001 s | 1.012 (0.965 to 1.050) | 11.1 |
| `asks.js` | 0.748 s | 1.064 (0.986 to 1.215) | 10.0 |
| `ask.go` | 0.788 s | 0.998 (0.985 to 1.019) | 9.7 |
| `ask.js` | 0.843 s | 1.010 (0.995 to 1.046) | 9.3 |

A Node program that does nothing but start small tasks costs more: 100,000 `setImmediate` in turn took 1.71 s instead of 1.31 s, one run each.

It costs most where a program switches threads or starts processes all the time. The kernel's recording adds more: `turns.c` took 0.98 s instead of 0.36 s in the one
run tried, and the whole answer took 105 and 149 s in two tries, instead of about 6.
With it, `turns.c` and `crowd.c` were right in cause, part and line (loads 25 and 16); no other planted program was run that way. The answer says so when watching made a run more than a quarter longer.
