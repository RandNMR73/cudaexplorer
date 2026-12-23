# One performance record

Every backend (CPU, NVIDIA GPU, Tenstorrent) answers the same questions in the same shape, so one command, one editor view and
one set of agent tools work on all of them. `perf/record.py` checks a record; a backend's tests must run it.

A record answers, in this order: how close is this to the machine's limit, where did the time go, which line caused it, and what
to try. It is JSON:

| Field | Meaning |
| --- | --- |
| `format` | `1` |
| `backend` | `cpu`, `cuda` or `tt` |
| `target` | `{name, detail}`: the machine and how the code was built for it |
| `subject` | `{file, function, digest}`: what was measured, with a digest of the source |
| `workload` | `{inputs, generated}`: the sizes and values used, and whether the tool made them up |
| `metric` | `{name, unit, value, low, high, samples, source}`: the headline cost, with its spread |
| `limit` | `{value, unit, reason, source}` or `null`: the least this machine could take for this work, and which resource sets it |
| `causes` | list of `{id, share, source, evidence}`; the shares and `unexplained` add up to 1 |
| `unexplained` | share of the cost no cause accounts for. Never hidden, never spread over the causes |
| `lines` | list of `{file, line, share, causes, source}`, the costliest first |
| `advice` | list of `{cause, try, predicted, why}`; `predicted` is `{low, high}`, the new cost over the old, or `null` |
| `caveats` | plain sentences: a busy machine, a counter that was not available, a model that stands in for the real chip |
| `answer` | one sentence for a person who reads nothing else |

`source` is one of `measured` (counted on that hardware), `sampled` (estimated from samples on it), `translated` (another machine
running translated code), `modelled` (computed, nothing ran), `simulated`, `recorded` (measured earlier or elsewhere).
A number without a source is a bug. A `modelled` number is never shown as a measurement.

## Causes

`id` is one of these, so results can be compared and graded:

`compute` (useful work, at the limit of the execution units), `scalar` (work that could have been vector or wider),
`dependency` (waiting on the previous result), `l1_miss`, `l2_miss`, `memory` (bandwidth or latency beyond the last cache),
`tlb`, `branch`, `frontend` (instruction supply), `divide` (long, unpipelined operations), `store_order` (a load that overlaps an
earlier store), `sync` (locks, barriers, atomics), `divergence` (lanes that do different things), `occupancy` (too few threads or
cores in use), `transfer` (host to device or chip to chip), `launch` (overhead of starting work), `overhead` (interpreter or runtime).

Add one here before using it.

## Grading

The grade is measured, not claimed. Each backend keeps planted programs: ordinary code with one known main cause, written without
naming it to the tool. `perf/grade.py` runs them and reports:

| | A+ needs |
| --- | --- |
| Right main cause | at least 9 in 10 of the planted programs, and no false alarm on the healthy ones |
| Time explained | at least 95% (`unexplained` no more than 0.05), with shares that come from evidence |
| Unmodified code | an ordinary file and function gives an answer, with nothing renamed or annotated |
| First answer | under 10 seconds from the command, on an idle machine |
| Proof | the advice for the main cause, applied, gives a win in an interleaved A/B run, inside the predicted range |
| Agents | the same record through the command line and through MCP |

Tune on some planted programs and report the grade on others that were not used for tuning. Say which is which.
A backend that cannot reach a line says so and keeps the lower grade.
