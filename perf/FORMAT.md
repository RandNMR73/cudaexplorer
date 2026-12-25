# One performance record

**What this is for:** one profiler for any kind of accelerator. A person or an agent asks "why is this slow?" the same way on a CPU, a
GPU, a Tensix grid, a TPU or something not built yet, and gets an answer of the same shape, down to the instruction and the single unit.
Nothing here may assume caches, threads, warps or even instructions: a machine is a tree of units, data moving between them, and
time in which each unit works or waits for a reason. A list that means nothing on some hardware is empty there, with a caveat if a
person would expect it.

Every backend (a kind of hardware: CPU, NVIDIA GPU, Tenstorrent, whatever comes next) answers the same questions in the same shape, so one command, one editor view and
one set of agent tools work on all of them. `perf/record.py` checks a record; a backend's tests must run it.

A record answers, in this order: how close is this to the machine's limit, where did the time go, which line caused it, and what
to try. It is JSON:

| Field | Meaning |
| --- | --- |
| `format` | `1` |
| `backend` | the name of its folder in `perf/backends` |
| `target` | `{name, detail}`: the exact machine (`name` is what tells two machines apart when records are compared) and how the code was built for it. Optional `load`: the machine's load before and after, and `cores`, how many it has, so that a page can say when others kept it busy. `reliable: false`: don't act on this answer |
| `subject` | `{file, function, digest}`: what was measured, with a digest of the source |
| `workload` | `{inputs, generated}`: the sizes and values used, and whether the tool made them up |
| `metric` | `{name, unit, value, low, high, samples, source}`: the headline cost, with its spread |
| `limit` | `{value, unit, reason, source}` or `null`: the least this machine could take for this work, and which resource sets it |
| `causes` | list of `{id, share, source, evidence}`, and `detail` for the hardware's own name for it (`NoC congestion`); the shares and `unexplained` add up to 1 |
| `unexplained` | share of the cost no cause accounts for. Never hidden, never spread over the causes |
| `units` | list of `{id, kind, parent, busy, share, causes, source}`: the parts that ran in parallel, such as threads and cores, GPCs and SMs, or tiles. `parent` is another unit's id or `null`; `busy` is the part of the run it was working; `share` is its part of the work |
| `moves` | list of `{from, to, bytes, busy, limit, source}`: data moved between two units (a memory is a unit too); `limit` is the link's most bytes a second, or `null`, and `busy` the part of the run it was in use, or `null` |
| `spans` | list of `{unit, name, start, end, cause, source}`: what a unit did when, in seconds from the start of the run. `cause` is `null` while it worked. A span inside another on the same unit is nested in it, and the outer one is listed first; things that overlap without nesting belong to child units |
| `timeline` | optional `{aligned, complete}` for `spans`: whether times in two units can be compared, and whether every unit of the run is there. The timeline page needs both to say what the run waited for. `path: true` says that `spans` are the critical path itself: one after another, whichever unit they are on, from the start of the run to its end. A span there may have `by`, the unit that ended the wait and handed over to this one, and `with`, the other side of the wait, as in `operations`; `null` is not known |
| `stages` | optional list of `{name, parent, share, causes, limit, bytes, saves, source}`: the named parts of one run, summed over its units. See below |
| `lines` | list of `{file, line, share, causes, source}`, the costliest first. Optional `function`: the name of the function the line is in, so that a whole program's hot line can be looked into on its own |
| `advice` | list of `{cause, try, predicted, why}`; `predicted` is `{low, high}`, the new cost over the old, or `null`. Optional `at_most`: the part of the run it could save if all of that time went away. That is arithmetic and not a prediction, so `predicted` is then `null` |
| `caveats` | plain sentences: a busy machine, a counter that was not available, a model that stands in for the real chip |
| `part`, `steps` | optional: which part of a job on many devices this is, and its steps. See "Parts of a job" |
| `energy` | optional: joules, watts and where they went. See "Energy and power" |
| `answer` | one sentence for a person who reads nothing else |

A stage is a part of the work with a name, such as a layer in a megakernel, a phase of a CPU program or a step of a Tensix pipeline.
`share` is its part of the units' total time; the outermost stages add up to 1 at most, and what is missing is waiting or gaps between
stages. `parent` is another stage's name or `null`: a nested stage's time is already in its parent's, so the two are never added.
`limit` is as above, or `null`; `bytes` is what it moved, or `null`. `saves` is `{low, high, source}`: the part of the whole run's time that
would go if this stage took half as long, or `null` when that can't be told. It needs the order and overlap of the stages, not only
their shares: speeding up a stage nothing waits for saves nothing. It is a prediction, so its source is `modelled` unless it was tried.

## Operations, and everything a program waits for

`operations` is an optional list of the things that took time one at a time, such as a request, a read, a lock, a page fault, a collective or a
copy: `{name, unit, with, cause, count, failed, seconds, blocking, bytes, file, line, source}`. One entry stands for all calls of the same kind
to the same place from the same line.

- `with` is the other side (`api.example.com:443`, a file, `rank 3`), or `null`. Leave out anything secret: no query strings, headers or contents.
- `seconds` is `{total, median, p99, longest}`; the last three are `null` when single calls weren't recorded. Below 100 calls, `p99` is `null`: use `longest`.
- `blocking` is the part of the whole run in which nothing else moved forward because of it, or `null` when that can't be told. `total` can be
  longer than the run when calls overlap. Only `blocking` time goes into `causes`: a slow request behind useful work costs nothing.

So a record covers the whole time from start to end, not only the time on a core: at every moment the program was computing, or it was waiting
for something that has a name. For the network, split a request where the evidence allows: finding the name, connecting, securing, sending,
waiting for the first byte, receiving. The time until the first byte includes both the trip and the other machine's work, and one side alone
can't tell them apart, so say that instead of guessing.

## Energy and power

`energy` is optional: what the program used, and where. `perf/energy.py` builds and checks it. Time and energy have different answers, so it has its own lists and never
borrows a time share: a line that waits for memory is slow and cheap, and one full of vector arithmetic is quick and dear.

Every number has a `kind`: `measured` (a meter or a counter of the hardware), `estimate` (the maker's own model, such as macOS's or a chip's telemetry that is
computed from activity), `modelled` (worked out here from counts and prices), `unknown`. `source` says, as everywhere, whether it was counted now, sampled, recorded
earlier or simulated; the two are different questions.

| Field | Meaning |
| --- | --- |
| `joules`, `kind`, `source`, `covers` | the total, and a sentence on what is in it (cores only? the whole board? other programs?) and who worked it out. These four are all a backend must give |
| `seconds` | the time those joules cover |
| `low`, `high` | the range a repeated run is expected to stay in |
| `watts` | `{average, peak, kind}`; `average` is `joules / seconds`, `peak` is `null` when power wasn't followed over time |
| `delay` | `joules * seconds`, in joule-seconds: less is better at both, so it says whether a slower and cheaper version is worth it |
| `idle` | `{joules, kind, why}`: what the machine would have used in that time without the program, when the total includes it |
| `causes` | `[{id, joules, kind}]`, with the ids of the record's causes. With `idle` and `unexplained` they add up to `joules` |
| `unexplained` | joules nothing accounts for. Never spread over the rest |
| `lines` | `[{file, line, function, joules, kind, causes}]`, the dearest first. It can hold lines that the record's `lines` doesn't. Never `measured`: no meter sees a line. `low` and `high` are optional |
| `units`, `stages` | `[{id or name, joules, kind}]`, for the record's own units and stages. One with a `parent` is inside it and not added again |
| `parts` | `[{name, joules, kind, shared}]`: parts of the machine, such as the memory or the fast cores. `shared: true` means that other programs' energy is in it, so it is not a part of `joules` |
| `clock` | `{hz, most, kind}`: how fast it ran, and the most it can (`null` when not known) |
| `steady` | `{joules, low, high, hz, kind}`: the same work at one agreed clock. A higher clock needs a higher voltage, so the same work can cost twice as much; `compare` and goals use this when both answers have it |
| `throttle` | the reasons the hardware gave for holding the clock back: `[]` is none, `null` or left out is not known |
| `model` | `{name, error, tested}` behind every `modelled` number: its error as a part of a total, and on what it was tested. Needed when a share is modelled |
| `fast`, `wakeups` | for a processor: joules on its fast cores, and how often an interrupt woke a core for it |
| `notes` | plain sentences that belong to the energy only |
| `needs` | with `kind: "unknown"`, `joules: null`: what would be needed to know it |

A backend fills it in with

    import energy
    rec["energy"] = energy.of(41.2, 0.83, kind="measured", source="measured", covers="the whole board, from its own energy counter, with its idle power",
                              idle={"joules": 9.1, "kind": "measured", "why": "11 W before the first launch"}, throttle=["power cap"])
    rec["energy"] = energy.unknown("a power meter on the board's supply; its log can be given with --set meter=FILE")

and gets `watts`, `delay` and `unexplained` worked out. Rules:

- A meter with one number for a whole board says nothing of a line. Give `lines` only from a model with a tested error, scaled to the measured total, `kind: "modelled"`.
- A run shorter than the meter's refresh has no measured energy. Repeat the work, or say `unknown`; never a number from less than about ten readings.
- `kind` is the weakest thing the number rests on.
- Records from before these fields hold `{joules, fast, wakeups, source, covers}` and still load; read them with `energy.kind(e)`.

`memory` is an optional `{unit, source, physical, allocated, allocations, peak, end, kernel_peak, notes}` for a program whose memory was followed: exact totals of what it allocated, and for the peak
and for the end `{footprint, program, error, parts, at}`. `parts` are `{name, bytes, source}` and add up to `footprint`, with a last one named `unexplained`; one below zero is memory that was asked for and
never touched. `program` is the footprint without the profiler's own part. It is in the record, and not only in the graph, so that an agent can see what the total is made of.

A backend can also return `flame`, paths of calls with the memory or time each stands for ([perf/flame.py](flame.py) says the format). `cli.py` takes it out of the record and keeps it in a file of its own beside
it, because it is large. A new kind of amount, such as energy in joules or the memory of a GPU, is one more entry in its `widths`; the command, the agents' tool and the page then show it.

`failed` is an optional `{code, said}`: the program ended with this exit code (128 and the signal's number for a signal), and these were its last lines, or `""` when they
weren't seen. `answer` then says so first. A backend that has nothing to explain raises an exception instead, with the same in words.

`overheads` is an optional list of what a system costs a program besides the program's own work, one entry for each kind and never one lump:
`{name, seen, count, seconds, blocking, file, line, source, why}`. `seen` is `seen`, `estimated` or `unseen`. An `unseen` one has no numbers, and
`why` says what stops this tool from seeing it: a kind that can't be seen is listed, not left out. `seconds` is over all units and `blocking` as
in `operations`; either is `null` when only the count is known. The entries overlap with `causes` and `operations` and are never added up. It is a
list of its own because an operation has a time, and these include counts without a time and kinds with neither.

A unit may have `states`, `{running, ready, blocked, source}`, three shares of its life that add up to 1. `ready` is able to run, with no core free.

A cause may have `parts`, a list of `{name, share, source, file, line}`: what it is made of, the largest first, each a share of the whole run.
Two names mean the same everywhere: `this profiler` is the profiler's own time, and `ready, but no core was free` is time in which others had the cores. `next` takes
both out of what a fix can save. A metric whose name ends in `while watched` has the profiler's time in it.

## Parts of a job

One job on many processors, GPUs or machines leaves many records, one for each process or device. `part` says which one this is, `steps` lines them up.
Both are optional, and `perf/parts.py` checks them. A record of the whole job is made from the parts' summaries ([docs/PERF_JOB.md](../docs/PERF_JOB.md)).

`part` is `{job, rank, world, local_rank, device, host, process, clock}`. Every field is there; what isn't known is `null`, never a guess.

- `job` is the same text in all parts of one run. `rank` counts from 0 and `world` is how many there are, so a missing part can be named.
- `device` is the device as the program names it (`cuda:3`, `TPU 1`, `socket 0`), without serial numbers or UUIDs. `process` is the process id.
- `clock` is `{kind, zero}`: the clock's reading, in whole nanoseconds, at the record's time 0. `kind` is `unix` (since 1970), `monotonic` (the machine's own,
  comparable only on one host until it restarts), `device` (comparable with nothing else) or `none`, with `zero: null`. It is where aligning starts,
  not proof that two parts agree.

`parts.here()` fills this in for the running process from what torchrun, mpirun and srun put in its environment.

`steps` is a list of `{step, start, end, from, source}`, with an optional `name`: one turn of the job's outer loop, such as a training step or a batch, in seconds from the record's
start. `step` is the program's own number when it gives one (`from: "program"`). When the tool counted them it is `from: "counted"`, and counted steps of two parts are
matched only after a shared event confirms that they are the same step. Time between steps belongs to none.
`name` is the loop the step belongs to (`train`, `eval`), for a program with more than one. Parts are matched by `(name, step)`, which occurs once in a part. Steps may overlap
or nest, as when the next batch is fetched during this one, so a reader never assumes that one ends before the next begins.

**Numbers that merge.** What is added up over parts is a tally, `{count, total, min, max, hist}`, of whole numbers: nanoseconds, bytes or counts, never fractions, because the
sum of fractions depends on their order. `hist` counts values in fixed boxes at most 12.5% wide, the same for everybody. `parts.merge(a, b)` gives the same
answer in any order and any grouping. A median or p99 comes from `parts.quantile` as a range that holds the true value. Quantiles, averages and "the ten longest" don't merge: keep
tallies, and work those out at the end. Merging the same part twice counts it twice, so whoever merges keeps the set of parts it has seen.

## Labels, slow moments and locks

`labels` is an optional list of what a program calls its own work: `{name, kind, from, file, line, count, time, waits, slow, source}`. One entry for each name, kind and origin, over all threads.
A backend that reads labels from another tool's file fills in the same fields.

- `kind` is `region` (has a length), `event` (a moment) or `value` (a number that changes, with `value: {mean, least, most}`). `from` is `program`, `nvtx`, `signpost`, `record_function` or `tracy`.
- `time` is a tally in nanoseconds: how long each region took, or the gaps between two events. It is `null` when single calls aren't known. There is no median or p99 field, because those don't merge.
- `waits` is `[{cause, item, seconds, file, line, source}]`, added up over all calls, the largest first. A region inside another is in both.
- `slow` is `null` when no call took much longer than the usual, or `{over, count, few, groups, examples}`. `over` is where slow begins, in seconds, always the edge of one of the tally's boxes, so that parts of a
  job can count theirs alike. With `few: true` there are too few calls to say why, and `groups` is empty. A group is `{count, reason, cause, seconds, part, file, line, by, detail, source}`: how many slow calls had this
  reason, and how much longer that part of them was than in ordinary calls, on average. A call can be in two groups. `calls` names up to 50 of them, `{start, number}`. For a lock, `by` is `{lock, thread, file, line, seconds}`: who had it. An example is one slow call,
  `{start, end, number, unit}` and whatever is known of it.
- A name must stay the same from call to call. A number at its end is split off ("ProfilerStep#12") and is the call's number. Regions with a number are also `steps`, with their `name`.

`locks` is an optional `{rows, chains, orders, system}`. A row is one lock: `{name, kind, waited, held, busy, taken_at, held_by, waiters, handed_over, holder_unseen, over_time, source}`.

- `waited` and `held` are tallies, or `null` when there was none or it can't be seen. `busy` is the share of the run in which someone had it. `kind` is `lock`, `read-write lock`, `condition`, `semaphore` or `interpreter`.
- `held_by` says who had the lock while others waited, for how much of their waiting (`seconds`), and in `while` what that thread did then. `handed_over` is waiting while the lock was let go and the next
  thread not yet running; `holder_unseen` is waiting for which no holder is known. Neither is given to a line.
- `chains` is `[{count, seconds, steps}]`: a thread that waits for a lock whose holder waits for another. `orders` is `[{locks, threads, steps, said}]`: locks taken in opposite orders, whether or not it came to a deadlock.
- `system` is `{locks, waited}`, the locks that only the system's libraries took.

`source` is one of `measured` (counted on that hardware), `sampled` (estimated from samples on it), `translated` (another machine
running translated code), `modelled` (computed, nothing ran), `simulated`, `recorded` (measured earlier or elsewhere).
In `units` and `lines`, `causes` is a list of `{id, share}`, each a share of that unit's or line's own time.
A number without a source is a bug. A `modelled` number is never shown as a measurement.

## Causes

`id` is one of these, so results can be compared and graded:

`compute` (useful work, at the limit of the execution units), `scalar` (work that could have been vector or wider),
`dependency` (waiting on the previous result), `l1_miss`, `l2_miss`, `memory` (bandwidth or latency beyond the last cache),
`tlb`, `branch`, `frontend` (instruction supply), `divide` (long, unpipelined operations), `store_order` (a load that overlaps an
earlier store), `sync` (locks, barriers, atomics), `sharing` (cores fighting over one cache line),
`imbalance` (some units finish early and wait for the rest), `divergence` (lanes that do different things), `occupancy` (too few threads or
cores in use), `transfer` (host to device or chip to chip), `launch` (overhead of starting work), `overhead` (interpreter or runtime), `network` (another machine: names, connecting, sending, the other
side's answer, collectives between hosts), `storage` (files and disks), `system` (the operating system: system calls, page faults, ready to run
but given no core), `waiting` (a timer, a person, or another process on this machine).

Prefer one of these with a `detail` over a new one: results from different hardware can only be compared through a shared name.
When none fits, add it here and in `perf/record.py`.

## Grading

The grade is measured, not claimed. Each backend keeps planted programs in its folder: ordinary code with one known main cause, written without
naming it to the tool. `python3 perf/check.py NAME --grade` runs them and reports:

| | A+ needs |
| --- | --- |
| Right main cause | at least 9 in 10 of the planted programs, and no false alarm on the healthy ones |
| Time explained | at least 95% (`unexplained` no more than 0.05), with shares that come from evidence |
| Any code | a whole program is explained as it is, and the planted programs cover every language the backend calls `proven`: one that is `untested` is listed so |
| Unmodified code | an ordinary file and function gives an answer, with nothing renamed or annotated |
| First answer | under 10 seconds from the command, on an idle machine |
| Proof | the advice for the main cause, applied, gives a win in an interleaved A/B run, inside the predicted range |
| Agents | the same record through the command line and through MCP |

Tune on some planted programs and report the grade on others that were not used for tuning. Say which is which.
A backend that cannot reach a line says so and keeps the lower grade.
