# From "why is it slow" to a gain you can trust

A loop for a person or an agent: find the bottleneck, change one thing, prove what it did, and go on until it is at the limit of the
hardware, or you can show what holds it. You change the code; these commands never do. The same loop is in the agent tools of [`perf/mcp.py`](PERF.md#for-agents), under the names on the right.

| Command | Agent tool | |
| --- | --- | --- |
| `why` | `explain` | what limits it now ([PERF.md](PERF.md)) |
| `next [ID]` | `next_steps` | for a saved answer: the bottlenecks in order, and the most each could save. Runs nothing |
| `causal` | `what_if` | for a program with several threads, by experiment: what a faster line would really gain. `next` then uses it ([PERF_CAUSAL.md](PERF_CAUSAL.md)) |
| `optimize` | `start_goal` | begin: check the results, time the first version, explain it |
| `try 'WHAT YOU CHANGED'` | `try_change` | build, check, time it beside the best version so far, explain it, keep the attempt |
| `attempts`, `goals` | `goal` | everything tried, also what failed, how close to the limit it is, and whether to stop. Runs nothing |
| `limit` | `state_limit` | state a part of the limit that you counted, where nothing here could. Runs nothing |
| `finish` | `finish_goal` | time the first version and the best one side by side, and end: at the limit, or with the gap explained |

All take `--json`.

## The loop

1. **Begin**, with a check for right results. Without a check there is no goal, because a fast wrong program is easy to write.

       python3 explorer.py optimize sum.c:average --check 'make test'
       python3 explorer.py optimize --repeat --same-output --run python3 report.py
       python3 explorer.py optimize --repeat --expect right.txt --build make --run ./report data.csv

   `--check` is a command that must exit with 0. `--same-output` holds the program to what it prints now, `--expect` to a file.
   `--run` and its command come last. A program is started many times only if you say `--repeat`. If it sends, writes, deletes or charges, say `--once`: it then
   starts one time for each attempt, and since one timing can't be told from noise, no gain is claimed.
2. **Read what is next.** Take the first bottleneck you can do something about. Its lines are where to look, and its advice is a hint and not an order.
   The most it can save is arithmetic: all the time that cause has (`alone`). It isn't a prediction. Where a prediction says the change also
   makes the rest quicker, `at_most` goes that far and the answer says so, so no prediction ever passes it. Unexplained time is a row of its own.
   A cause can have several parts; advice about one part says so and has that part's ceiling. Two things are named below the list and never in it, because no change to
   the program saves them: this profiler's own work, and time in which other programs had the cores.
3. **Change one thing**, then `try` it with a note. With two changes at once you can't know which one helped. `--kind` says what kind of change it is.
4. **Read the verdict.** After `faster`, that version is the one to beat. After anything else, undo the change or build on it; the best version's files are kept (`best_files` in the JSON).
5. **Go on until it is at the limit**, then `finish`. The first gain is not the end. If you end before, `finish` asks why.

## The verdicts

| | |
| --- | --- |
| `faster`, `slower` | right results, the two ranges of times don't touch, and the middles differ by 2% or more (10% when the two could not be timed side by side) |
| no clear difference (`unclear`) | the difference is inside the noise, or there were too few timings, or the hardware's own answer calls itself unreliable. **Not a gain** |
| wrong results (`wrong`) | the check failed, or it didn't build or run. Never a gain, however fast |

For a program, both versions run in turns, after one untimed start each, so that a change in the machine's load hits both. The range holds the
median with at least 93% confidence; with five timings it is the fastest to the slowest. On a busy machine ranges are wide and small gains stay unclear: use `--runs 15`, or `try --again` later.

## A goal about memory

`--memory` with `--repeat --run` makes the goal to hold less at the peak:

       python3 explorer.py optimize --on cpu --memory --same-output --repeat --run python3 report.py

Each version runs alone several times and the kernel's own highest count of its memory is compared, the number `/usr/bin/time -l` calls the peak footprint. What the program's child processes hold
isn't in it. The verdicts are `smaller` and `larger`, by the same rules, and `next` lists the lines that held most at the peak. A goal about time notes a change in memory, and one about memory a change in time,
when it is clear, so that a gain in one that costs the other doesn't go unseen.

## Energy

Where the energy is known, every attempt has it beside the time, and a change that is faster but uses more energy is said so in as many words, and the other way round. `compare` does the same for two answers.

    python3 explorer.py next --by energy                                 the same answer, ranked by the joules each cause and line has
    python3 explorer.py optimize sum.c:average --check 'make test' --by energy      a goal about joules: `less` is then the verdict that counts, and time is watched

A program's energy is counted at every timing where the hardware can do that for one process (`OWN_ENERGY`; on a Mac, the processor cores). Not when the program leaves over 2% of its
work to processes it starts, because their energy isn't in the count. Elsewhere it comes from the answer, so one number for each attempt and no verdict on a small difference.
The same work costs more at a higher clock, up to twice as much on this Mac. A function's energy is therefore also given at one clock, and that is what is compared. A program's isn't, so against
a version that ran earlier a difference under 50% isn't called one. Beside each other, in turns, both see the same clocks.
An answer whose energy is only a total can't be ranked; `next --by energy` then says what is missing.

## How close to the limit

The goal is the least time the hardware allows, unless you set a cost that is good enough with `--until`. That least time is the longest of three: for
arithmetic, for bandwidth, and for latency, which is work that waits for the work before it. Each is a count over a rate, shown with where both come from.
Every round says what percent of the limit is reached, after `try`, in `attempts` and after `finish`:

    At 83% of the limit for the work it does now: 1,422 cycles, and the least is 1,174 cycles, set by latency.
      - latency, work that waits for work before it: 442 steps (counted) at 0.376 a cycle (modelled) is 1,174 cycles.
      - bandwidth: 32,768 bytes (counted) at 46 a cycle (measured: P1.l1.read) is 712 cycles.
      - arithmetic: 8,210 operations (counted) at 16 a cycle (modelled) is 513 cycles.

**There are two limits, and each percentage says which it is of.** One is for the work the program does now. A change that removes work lowers it, so
the percentage can fall after a real gain; then the old limit is shown beside the new one. The other is for the least work the task needs. Only
somebody who can count that knows it, so it isn't known until it is stated.

**What isn't known is named, and then there is no percentage.** The counts come from `explorer.py roofline`, where the project has it and it can count the
program: a C or C++ function on this Mac, for example, and not Python or a whole program. A limit longer than the run itself is called wrong.
Arithmetic counts at the rate of the widest instructions, or a loop without vectors would look finished.

**You can state a part that you can count**, from the code, the data and the hardware's own numbers, and never from the program's time:

    python3 explorer.py limit --of now --part latency --count 2e8 --unit rounds --rate 5.05e8 --rate-source modelled \
        --count-from 'the loop: each round needs the one before' --rate-from '8.03 cycles a round (cycles), at 4.056 GHz (chips)'

It is marked as stated. Nobody checked it, so it doesn't end a goal by itself.

**A goal ends in one of these ways:**

| | |
| --- | --- |
| at the limit | the cost is within 1.1 times the limit for the work it does now. Only less work would help. A limit set by latency isn't enough, because a chain can often be broken |
| explained | short of the limit, `finish` asks for `--held-by`, `--evidence` (an attempt's number or a saved answer's id), and `--not-tried KIND='WHY'` for each kind of change that no attempt has: `algorithm`, `layout`, `vectors`, `threads`, `compiler` |
| at a target | the cost you set with `--until`. The percent of the limit is still shown |
| stopped | you can always stop: `finish --as-is` takes the last timing, `finish --drop` runs nothing. The goal then says that its gap isn't explained |

Without a gain `finish` times the first version once more, unless the goal began with `--once`, so that the percentage is of now. A goal about memory or energy has no such limit and ends when you say.

Several attempts in a row without a gain are no reason to stop. It then names the kinds of change that nobody tried yet.

## What is kept

A goal is in `~/.cache/kernel-explorer/goals`, readable only by you: every attempt with its change, times, causes before and after, and verdict. To time
two versions side by side it also keeps copies of the program's folder (the first version and the best), **with whatever else is in that folder**,
without `.git` and up to 200 MB. Give `--folder` if the program is in a folder with other things. The copies are deleted by `finish`, or
after 14 days. A program that uses files by absolute path reads the same ones from both copies.

Hardware that costs money is refused here: no option and no tool argument approves a cost.

## An example, start to finish

`perf/example/visits.py` counts visits to a site and is slower than it should be. This is a real run, on a busy Mac,
from before the tools showed the limit: no part of it is known for a Python program. Copy it to a folder of its own and begin:

    $ python3 explorer.py optimize --on cpu --repeat --same-output --run python3 visits.py

The first bottleneck is `overhead`, running Python code, nearly all of it at one line: `if person not in people:`. `people` is a list, so each visit is
compared with every person seen so far. Three attempts followed, each after an edit:

    $ python3 explorer.py try 'a comment only'
    $ python3 explorer.py try 'a set, and coarser rounding'
    $ python3 explorer.py try 'a set in place of the list'
    $ python3 explorer.py finish

    python3 visits.py is faster: 0.04x the first cost, between 0.0274x and 0.0528x. Timed beside the
    other version.

      Check   the output must stay the same

    Attempts
                               cost                       beside
      0   first version        1.74 s (1.26 to 2.38)
          measured
      1   no clear difference  2.28 s (1.97 to 3.75)      1.03x of 0's 2.21
          a comment only. The difference is inside the noise.
      2   wrong results        0.122 s (0.0497 to 0.498)  0.0525x of 0's 2.32
          a set, and coarser rounding. Line 8 of the output should be 'seconds 14965.3' and is 'seconds
          14954.1'.
      3*  faster               0.143 s (0.127 to 1.03)    0.0426x of 0's 3.36
          a set in place of the list
      * the best so far

    Attempt 3, cause by cause
                     before    after
      overhead         2.39   0.0598  s
      system          0.602   0.0617  s
      compute          0.33  0.00284  s

Three things to see here. Attempt 1 took 2.28 s against the first version's 1.74 s, which looks slower; beside each other they are the same, and the
machine had changed. Attempt 2 was as fast as the third and is no gain, because it printed another number. And the fix was not the backend's
general advice (move the loop to compiled code) but what its line and cause pointed at.

**Instructions, beside the time.** On a Mac, a C or C++ function and a program also get the processor's own count of the instructions they ran, as a column beside the time (for a program: its first
process, starting it included). It hardly changes from run to run, so on a busy machine, where the time says "no clear difference", it still shows whether a change did anything. It never decides a
verdict: fewer instructions can take longer, and only the time counts as proof.

An agent does the same with `start_goal {"command": ["python3", "visits.py"], "folder": "/path/to/copy", "on": "cpu", "safe_to_repeat": true, "same_output": true}`,
then `try_change {"note": "a set in place of the list", "cause": "overhead"}` after its edit, then `finish_goal {}`.

## Does it work for an agent that has never seen it?

`perf/trial` is the test. It has five programs, of which one can't be made faster, and a judge that trusts neither the agent nor these tools: it checks the
results with inputs the agent wasn't told of and times both versions itself. It also checks that the percent of the limit follows from the limit's own
numbers and from the judge's timing, and that a goal ended short of the limit explains its gap.

    python3 perf/trial/trial.py begin DIR     # makes the folder and prints what to tell the agent, and nothing more should be told
    python3 perf/trial/trial.py grade DIR     # afterwards
