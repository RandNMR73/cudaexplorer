# The CPU backend

Says why a C or C++ function, or a whole program, is slow on this Mac. It needs an Apple chip and the full Xcode; no root, and the
file isn't changed.

    python3 explorer.py why sum.c:average         # one function
    python3 explorer.py why program.c             # a file with a main, as it is, threads included

## One function: its real run first

- **The file has a `main`:** the function is explained inside the program's own run, with its real arguments and data. The shares count its own
  time only, from all its callers together; what it calls, and its waits for locks, aren't in them.
- **There is no `main`, the run hardly gets to the function, or you give a size (`--set n=1000000`):** it is called on its own. Inputs you
  didn't give are made up, and the answer's first sentence says so, with the amount of data. In the record: `workload.made_up`, `workload.bytes`.
  When a real run was tried first, the answer says why it wasn't used.
- **The program ends with an error:** that is the answer, and nothing is explained with made-up inputs in its place. Give a size to look at the function on its own.

A function that the compiler would merge into its callers is kept apart for this, and the answer says that too.

## Where the numbers come from

| Number | How |
| --- | --- |
| cycles and instructions of each thread | exact: macOS counts them for every thread, performance and efficiency cores apart |
| the system's own time (page faults, calls) | exact: macOS keeps it for every thread |
| mispredictions, late instructions, page-table misses | hardware counters, sampled every 0.25 to 1 ms by an instrument the tool builds with Xcode |
| which core, which line | the same samples |
| lock waiting, threads finishing early | timed inside the program by a small library linked beside it |
| which cache served an access, and lines two cores fight over | **simulated**: the program is built a second time to report its addresses, which are replayed through caches of this chip's sizes |
| the time a loop needs with everything at hand | **modelled**: a small out-of-order core with this chip's measured latencies and widths |
| what each event costs | measured on this chip by `calibrate.c`, kept in `costs/` or measured on the first run |

The replay watches a program's first half second whole and then stretches of it. When the samples say that a line cost time and the replay hardly
saw it, a second replay leaves everything else alone and goes to that line, however long the preparation before it. Each loop is
priced only by what was seen at its own lines. If a line still wasn't reached, the answer says which, and its misses stay `unexplained`.

A wait gets at most its count times its measured cost. Waits overlap in this core, so if they come to more than the time there is, each
gets its part. If they come to less, the rest is `unexplained`.

A load that misses both the page tables and the first cache pays for both, so each cause gets its own count times its own price: a first-level
page-table miss 6 cycles, a page walk about 32, a line from the second cache about 17. Those prices moved between calibrations (page
walks by a third, shared lines and locks by 30%, others by 5 to 15%), so a price is a range: time left over may still belong to the events that
were counted, up to the top of their ranges. When the first two causes are closer than that, the answer names both and says so.

Which line is slow is one question, which data is another. When a whole program waits for memory or its threads share lines, `python3 explorer.py data FILE` names the array, the struct and
the field, and says what another layout would do: [LAYOUT.md](LAYOUT.md).

The counter of page walks also counts those that the core began after a wrong guess and threw away. Nobody waited for them, so no more walks are priced than
first-level misses of finished instructions. When a program follows pointers, the load and its misses are one wait, and share what time there is.

`branch` is wrong guesses, with the time to undo what was started after them. `frontend` is the cycles in which no instruction arrived although the guesses were right, which is what many short jumps
cost. A wrong guess leaves about 9.8 such cycles itself (measured with a loop of random branches); those stay with `branch`.

A function's cycles are taken on performance cores only, even when the system moves the thread: macOS counts the two kinds of core apart.

Loads and stores have units of their own but also a limit together: calibrated with eight loads and four stores a turn, 3.84 a cycle, where the
units alone would allow 4.9. Loads and stores in pairs can take longer still (four of each took 2.7 cycles, and the model says 2.1); that is not modelled.

**The predicted range.** Low: the fewest cycles the same operations could take on this chip's units, and never more than the other causes leave;
less two standard errors when there are few samples. For several threads it is in time, so it also leaves out what the threads lost to other
programs and to efficiency cores. High: an assumption, that a fair try removes at least 40% of the cause in the one loop that has most of it. For
`sharing`, `sync`, `imbalance` and `system`, which belong to the threads or the system and not to a loop, it is 40% of the whole cause.

## Energy

The total is macOS's own count for the thread, in nanojoules, performance and efficiency cores apart (`thread_selfcounts`, kind 6; it needs no rights). It is Apple's estimate, not a meter, and it
covers the cores: not the memory chips, not the Mac's idle power. macOS adds it up only when a thread leaves its core, so a plain read is up to 2 ms of work late. The tool sleeps for a
microsecond before each read, which brought the scatter of short windows from 38-146% down to 2-4%.

Which cause and line it went to is **modelled**. `joules.c` runs small loops with one kind of work each, and ordinary C loops, and reads the count around them; `joules.py` fits a price to each kind
of instruction, to a cycle, a line from the second cache or from memory, and a wrong guess. A loop is compared with a yardstick loop run just before and after it, so the clock and voltage of the moment
cancel. An answer's shares are those prices times what the machine code and the counters say was done, and never more than the counted total; the rest is `unexplained`.

One thing the prices can't see: arithmetic on numbers that change a lot costs more than on numbers that hardly change, for the same instruction. That is part of the error that is stated with every answer.
A line needs 25 samples before its waiting is counted. A chip without prices gets the total and the command that measures them.

**The error** is measured on ordinary loops that neither the prices nor the choice of what has a price ever saw (`x_` in `joules.c`), and is written in the prices file and in every answer. For the M3 (macOS 15.8.1, clang 17,
three sittings on 25 December 2026, 40 loops to fit) those seven loops are off by 13% on average and 25% at worst. The loops the prices were fitted on are off by 9% on average and 46% at worst,
for single kinds of work. The three sittings are 1% apart. An earlier fit had been tried on the same seven loops; nothing was chosen by what they said. A price of 0 means that the work costs
no more than the cycles it takes. A line from memory costs about 9 nJ to read and 8 to write, in the memory and on the way to it. That was measured apart, system-wide, and is never added
to the cores' total.

**One loop carries all prices**, the yardstick. Once it read a quarter low: the Mac's chosen Xcode had changed, and the newer compiler made other machine code of the same C. Every
price of that sitting was then too high by the same factor, and nothing inside the sitting showed it. So the yardstick is now written out in assembly, a sitting that stands
apart from the others or from the prices already known by more than 10% is refused, and the stated error includes how far loops are from themselves between sittings.
A cost taken from one clock to another has the error of that step in its range. The held-back loops came within 3% of themselves, but five functions that ran in Low Power Mode cost 5 to
14% less than the curve says, so the range is 15% each way. Two answers that ran at about the same clock are compared by what was counted instead, and a difference under 10% isn't called one.

Checked afterwards on six programs in `planted/` and one with a known hog: five functions, run at clocks from 2.2 to 3.7 GHz, came within 4% of themselves at one clock. Under 2.05 GHz the
curve isn't used, and there it would have been off by up to 23%. The hog's three costliest lines came out in the order that a count for each thread gives, at 56, 16 and 11% (counted: 58, 25 and 12%).
Of the energy, 0 to 31% stays unexplained: most in `checksum.c` and `bucket.c`, next to none in `mix.c` and `energy.c`.

## A busy Mac

Every record has `target.load`, before and after, and `target.reliable`. The answer starts with "Not reliable" when the threads were kept off the cores
for over a quarter of their time, over 35% of the samples belonged to other programs, most of the program ran on efficiency cores, the recorder
lost most samples twice, or more of the time couldn't be checked than the first cause leads by. The causes that were seen are still listed, but don't act on them. `prove` uses the pairs of runs that were held back least.

## Counters that are not used, and why

| Counter | What calibration showed |
| --- | --- |
| `L1D_CACHE_MISS_ST` | about one a store even when every store hits |
| `L1D_CACHE_MISS_LD` | counts loads, not lines, so a loop that streams counts several for each line |
| `MAP_STALL` | any stall at all; it names no cause |
| `MAP_*_UOP` | include work thrown away after a misprediction |
| cycles or instructions as the sampling trigger | the recorder never finishes; the tool refuses it |

## Limits

- Causes come from the performance cores. Time on efficiency cores is assumed to split the same way, and the record says how much there was.
- Another program sharing a core pollutes a sample. Samples that disagree with the thread's exact counts on performance cores are left out, and
  the record says how many. Where the rest still differ by over 3%, or hardly any of the thread ran on those cores, that part of the time is `unexplained`.
  A program that takes about as many cycles an instruction as yours can't be told apart this way.
- On a very busy Mac (a load of 40 or more on 8 cores) Xcode's recorder loses samples, sometimes all of them. The tool then records once more, and
  says so if that fails too. Such a load also changes the program: threads that rarely run together rarely fight over a line.
- Two loops that take turns faster than the samples come (every 500 us) can't have counters of their own: each count goes through both. Their time is
  still sampled apart, and when the replayed turns of each add up to the instructions of a call, those are used for each loop's own rate. Misses and
  wrong guesses stay an average of both. In a whole program, and in loops that share their lines, nothing is done about it.
- Taking a sample runs 7,500 to 12,000 instructions inside the system, in the counts of the thread it interrupts. In code that waits for memory that
  is a third of what a sample counts. 7,500 are taken off each one, but never more than half of it.
- Several cores at full work can slow one another down in bursts, even with all data in the first cache: a turn of the loop of `waves.c` takes 5.4 cycles
  on one core and mostly on four, but for some milliseconds at a time 9 to 10 on all of them, at the same clock. Separate processes do it too. No
  counter found here shows it, so that time is unexplained.
- Most of the wait is Xcode's recorder starting and saving. When a function is one loop whose instructions account for its exact cycles to within
  5%, nothing is left for a counter to explain, so nothing is recorded and the full answer takes a second or two. Pass `--record` to record anyway.
  The loop also has to move the bytes a call moved: a vector loop and the one for its leftover elements have the same lines and can take the same
  cycles an instruction. Until 25 December 2026 only the cycles were compared, so a vectorized loop could be called `scalar`, as `mix.c` was.
- When five or more whole-number operations a turn hang on a counter that changes every cycle, a turn that should take 1 cycle takes 1.4 to 1.7
  here; with the same operations on values that don't change it takes 1. Fourteen such operations take only 1.96, so no number of units explains it, and
  no counter names it. That difference stays `unexplained`.
- Xcode's recorder costs about 4.4 seconds around any program on a fairly quiet Mac: 2.0 to start, 0.8 to save, 1.7 to export. Fewer counters or a
  shorter window don't change that. The addresses are replayed during the export.
- Time in system libraries is `unexplained`, except for locks. Time in the kernel is `system`.
- A program is run three times in a sandbox (four when samples were lost): recorded, plain, and with its addresses watched. It can't write outside a temporary folder, use the
  network or read your home folder, so a program that needs its data files fails; the answer names the file and prints a command that runs it with `why --run`, beside its data.
- A function's arguments must be numbers or pointers to numbers. For others, give a file with a `main` that calls it.
- Made-up sizes fit in the first cache, though the function may reach more data by itself. Give your own (`n=1000000`) to see what memory costs.
- Not covered on their own: x86, Python, C++ templates and methods (time spent in them is seen when a function or `main` that calls them is explained), OpenMP, Grand Central Dispatch, and programs with several source files.

## Flags

- A `compile_commands.json` in the file's folder or one above it, or in a build folder there (`build`, `out`, `cmake-build-*` and the like), is used when it lists the
  file. The search ends at the folder with `.git`. Only flags that change what the code means or how it is optimized are taken; the answer names what it left out.
- `--flags='...'` comes after those, so yours win. Relative places are looked up from the folder you are in, then from the file's.
- With no `-O`, it is `-O3`, and the answer says so when the project's own flags have none. With no `-std`, a C++ file gets the newest of C++20, C++14 and C++98 that it compiles with.
- The close-up views build the same file with its project's flags too, but choose `-O` and the processor themselves.

## Changed since the runs below, and not graded

The explanation of a function inside its real run, two new costs (a stored value that is handed over sooner than its full price, and atomic
updates one after another) and a price for loading a just stored value that competes with the counted waits. The 40 tuned programs were not run again with these.
`planted/cases.json` has 15 new held-out programs. They have never been run.

## Known gaps

**This is not an A+.** That needs a passed grade, with 5% or less unexplained. The last grade failed, and the code has changed since without a new one.

On 24 December 2026 commit `ba8366f` was run on the 40 programs marked `tuned`: 37 once, and `maze.c`, `stations.c` and `peaks.c` three times. Every run named the
expected cause and none crashed. These programs were used to develop the tool, so this shows that nothing broke, not that it is right on new code. `tree.c`, one of the
13 that were held out in the last grade, was run three times beside them and is counted apart: it is a **miss**.

| Program | Gap | Unexplained | Load on 8 cores | Why |
| --- | --- | --- | --- | --- |
| `differ.c` | over 5% unexplained | 28.5% | 6 | not known |
| `grades.c` | over 5% unexplained; its expected cause was changed after a result was known, see below | 11.3% | 8 | not known |
| `stations.c` | right three times, each time "too close to say": page look-ups and waiting for the step before took 53 and 36%, 50 and 38%, 54 and 35% | 0.5%, 0.2%, 0.4% | 8 to 7, 7 to 8, 8 to 7 | the prices of these events are only known to about 20% of the time |
| `triangle.c` | right, but "Not reliable" | 0.0% | 8 to 11 | its threads were kept off the cores for 28% of their time |
| `tree.c` (not one of the 40) | **miss**: wrong cause in runs 2 and 3. Expected memory; memory and page look-ups took 36 and 36%, 33 and 35%, 28 and 38%, "too close to say" every time | 4.6%, 8.1%, 5.3% | 9, 9 to 8, 6 to 8 | most steps of the search probably need both, and the prices aren't known well enough to rank them |

Changed since that run, on 24 December, and not run again on the 40. All of it was measured on a busy Mac (load 40 to 90), by counts of cycles and events:

- `stations.c`: the calibration's chase through 1,000 pages nearly filled the first cache, so lines that had been pushed out made a first-level page miss look
  like 7.1 cycles. With 400 pages and short tries it is 6.0, the same six times. One run now names page look-ups alone: 51%, and 38% for the step before.
- `tree.c`: three things. 78 page walks were counted for every 1,000 instructions, but only 14 first-level misses by instructions that finished: the rest followed
  wrong guesses, and in a chase without wrong guesses the two counters agree (0.81 and 0.80 a step). With that alone memory came first, but 19% was unexplained.
  Undoing a wrong guess took 17 to 18 cycles in three runs (`MAP_REWIND`), where the price, from a small loop, has about 5: the more was started after the guess, the more
  there is to undo. That is now counted, as `branch`. And samples that ended in the few instructions around the loop got no memory time, though the loop had run
  in each of them; they now count with it. One run at load 78 to 89 then gave memory 53%, wrong guesses 19%, page look-ups 14% and 0.3% unexplained. The waits
  that were counted come to a little more than the time there is, so they share it: the 0.3% says that they are enough, not that each is exact.
- `differ.c` stays as it is. The model says 1.0 cycles a turn. The same call on the same data took 1.08 to 1.43, most often 1.25. A guess: the time is in how the core hands
  ready instructions to its units, which differs from call to call. Nothing counted here shows that, and no cause in the format means it.
- `grades.c` stays as it is. With marks in a short repeating order each path costs 1.04, 1.53 or 2.03 cycles, where the model has about 1.1 for the mix, so the gap is
  probably in how quickly instructions arrive. Counting the jumps taken was tried and dropped: a program that touches few pages can do without the page counter that is
  in the way, but the jump counter gave 1.0 a turn where the code has 2, and explained nothing. No counter here shows a cycle in which only some of the
  instructions arrived.

Two programs had a gap on a busy Mac only. Load is the likely reason, not a proven one: how samples are checked also changed between the two commits.

| Program | `143a335` | `ba8366f` |
| --- | --- | --- |
| `plain.c` | 18.7% unexplained, load 57 to 100 | 0.7%, load 6 |
| `tint.c` | 11.6% unexplained, load 55 to 57 | 0.2%, load 6 |

Another program that takes about as many cycles an instruction as yours can't be told apart in the samples, so on a busy Mac a cause can still be wrong without a
warning. Samples that don't fit the exact counts count as `unexplained`, see "Limits".

## The last grade: not passed

**No grade is claimed.** Commit `9096c77` was graded once, on 23 December 2026, and failed all four checks of `perf/check.py`. The checks count the `held`
programs only: 13 written before the tool was changed and not run until the grade. The first and the last lines give the load: it began at 10.6, reached 37, and was
between 15 and 32 while the held-out programs ran, on 8 cores. The Mac was not quiet, which probably hurt the times; what it did to the rest isn't known.

```
9096c77 CPU: name front-end and kernel time, price in ranges, time on P cores
20:00  up 8 days,  4:46, 5 users, load averages: 10.62 11.33 14.34
ok  tuned average.c                    want dependency  got dependency  unexplained 0%    1.4 s
ok  tuned brighten.c                   want memory      got memory      unexplained 0%    9.7 s
ok  tuned positives.c                  want branch      got branch      unexplained 1%    6.94 s
ok  tuned scale.c                      want divide      got divide      unexplained 0%    1.15 s
ok  tuned blend.c                      want compute     got compute     unexplained 3%    5.3 s
ok  tuned broken.c                     want scalar      got scalar      unexplained 2%    1.02 s
ok  tuned tally.c                      want sharing     got sharing     unexplained 0%    11.35 s
ok  tuned triangle.c                   want imbalance   got imbalance   unexplained 0%    8.63 s
ok  tuned ledger.c                     want sync        got sync        unexplained 1%    8.64 s
ok  tuned checksum.c                   want dependency  got dependency  unexplained 0%    0.91 s
ok  tuned orders.c                     want memory      got memory      unexplained 0%    5.71 s
ok  tuned keep.c                       want branch      got branch      unexplained 0%    6.42 s
ok  tuned bucket.c                     want divide      got divide      unexplained 0%    0.81 s
ok  tuned mix.c                        want compute     got compute     unexplained 1%    5.19 s
ok  tuned letters.c                    want sharing     got sharing     unexplained 1%    5.76 s
ok  tuned darts.c                      want sync        got sync        unexplained 1%    6.83 s
ok  tuned fractal.c                    want imbalance   got imbalance   unexplained 1%    9.88 s
ok  tuned sensors.c                    want tlb         got tlb         unexplained 0%    6.22 s
ok  tuned fade.c                       want scalar      got scalar      unexplained 0%    1.54 s
ok  tuned shade.c                      want compute     got compute     unexplained 0%    6.06 s
ok  tuned bins.c                       want sharing     got sharing     unexplained 1%    5.91 s
ok  tuned progress.c                   want sharing     got sharing     unexplained 0%    15.5 s
ok  tuned differ.c                     want scalar      got scalar      unexplained 29%   8.28 s
ok  tuned louder.c                     want scalar      got scalar      unexplained 1%    0.88 s
ok  tuned energy.c                     want dependency  got dependency  unexplained 3%    1.08 s
ok  tuned wrap.c                       want divide      got divide      unexplained 3%    1.45 s
NO  tuned stations.c                   want tlb         got dependency  unexplained 0%    7.71 s
ok  tuned stripes.c                    want sharing     got sharing     unexplained 0%    8.9 s
ok  tuned peaks.c                      want sharing     got sharing     unexplained 0%    6.45 s
ok  tuned tint.c                       want scalar      got scalar      unexplained 1%    18.6 s
ok  tuned plain.c                      want scalar      got scalar      unexplained 0%    6.43 s
ok  tuned people.c                     want memory      got memory      unexplained 0%    5.19 s
ok  tuned maze.c                       want l1_miss     got l1_miss     unexplained 5%    7.35 s
ok  tuned growth.c                     want dependency  got dependency  unexplained 0%    1.04 s
ok  tuned sensor.c                     want divide      got divide      unexplained 4%    1.82 s
ok  tuned grades.c                     want frontend    got frontend    unexplained 12%   8.83 s
ok  tuned tickets.c                    want sync        got sync        unexplained 1%    10.81 s
ok  tuned orbits.c                     want imbalance   got imbalance   unexplained 1%    15.5 s
ok  tuned rotate.c                     want compute     got compute     unexplained 4%    1.99 s
ok  tuned waves.c                      want compute     got compute     unexplained 1%    12.16 s
ok  held  machine.c                    want branch      got branch      unexplained 6%    8.52 s
ok  held  varint.c                     want branch      got branch      unexplained 0%    8.58 s
ok  held  join.c                       want memory      got memory      unexplained 0%    4.53 s
ok  held  friends.c                    want memory      got memory      unexplained 0%    4.82 s
ok  held  tokens.c                     want l1_miss     got l1_miss     unexplained 0%    4.96 s
NO  held  queue.c                      want l1_miss     got None        unexplained 67%   8.98 s
ok  held  summaries.c                  want sharing     got sharing     unexplained 1%    4.54 s
NO  held  seeds.c                      want sharing     got dependency  unexplained 1%    4.78 s
ok  held  soften.c                     want compute     got compute     unexplained 10%   18.98 s
ok  held  mixhash.c                    want compute     got compute     unexplained 0%    1.68 s
ok  held  tree.c                       want memory      got memory      unexplained 11%   8.87 s
ok  held  rounds.c                     want memory      got memory      unexplained 0%    16.54 s
ok  held  trend.c                      want dependency  got dependency  unexplained 14%   21.79 s
FAIL  right main cause: 11 of 13
FAIL  time explained: 8 of 13 at 95% or more
FAIL  first answer: slowest 21.79 s
FAIL  proof: 7 of 11 fixes won inside the predicted range
exit 1
20:13  up 8 days,  4:59, 5 users, load averages: 33.09 23.28 18.06
```

Changed since, and not graded: how the replay covers a program whose costly loop comes after a long preparation. Before, such a loop could get the rate of
the preparation, or no cause at all: `at = next[at]` through 32 MB, after a shuffle of 8 million numbers, was 91% `unexplained`.
A long chain of steps in code without a loop, or inside one long turn, is now `dependency`. It was `compute` before: 4,000 lines of `x = x * K + 1` got "96%
useful work, at the limit", and the same steps in four separate chains took a quarter of the cycles. `settle.c`, `tone.c` and `panel.c` (healthy) were
planted for it, and were written and tried while fixing it, so they are tuned.
Also how samples are checked. The check was left out when over 10% of a thread's cycles were on efficiency cores, and at a load of 224 to 258 `maze.c` was
given the wrong cause with nothing `unexplained`. Mixing another program's work into kept recordings gave the same wrong answer, and now doesn't.

What this does not prove:

- `grades.c` was relabelled from `branch` to `frontend` **after** its result was known, because the counters show the core had learned its branches. Its `ok` is not
  a cause the tool got right. It is a `tuned` program, so it is in none of the four checks.
- `tuned` programs were used to develop the tool. Their results show that nothing broke, not that the tool is right on new code. The 13 `held` ones are now tuned too.
- The causes of the held-out programs were set by how they were written, not checked by a measurement first. For `seeds.c` the fix won only about 8%, within
  the noise, so its label may be wrong. It counts as a miss.
- The `ok` of `tree.c` depended on the run. In six later runs, three of them with the graded code, page look-ups and memory were too close to say.
- Why 67% of `queue.c` is unexplained isn't known, nor the 10 to 14% of `soften.c`, `tree.c` and `trend.c`.
- The predicted range is not reliable yet: of the 11 held-out fixes, 7 landed inside it, 1 beat it, 1 fell short and 2 had no prediction.
- Whether the first answer comes within 10 seconds on a quiet Mac has not been shown for every program.
- Everything was measured on one Apple M3.
