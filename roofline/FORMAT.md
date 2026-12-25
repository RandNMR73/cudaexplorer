# The roofline's data

`explorer.py roofline … --json --all` prints a document. The page draws the same one. `--json` alone leaves out the source, the time axis and the ceilings no point rests on.

## A document

| Field | What |
| --- | --- |
| `id`, `title`, `when`, `on` | what it is called, when it was made, and the chip or design |
| `from` | who counted: `cpu`, `cuda`, `amd`, `tt`, `points` (a file of yours) or `answer` (a saved answer of `why`) |
| `cores` | the scope the ceilings are for, such as `P1`, `all8` or `chip` |
| `chip` | `{id, name, kind, page, scopes, levels, ceilings, unknown}` |
| `points` | a list of points. The first is the whole and the others its loops. A Tenstorrent report has one for each operation, and none for the whole |
| `log` | the time axis: `{id, name, start, seconds, rate, intensity, limit, what, share}` for each stretch, or empty |
| `notes` | what to know before trusting it |

## A point

| Field | What |
| --- | --- |
| `seconds`, `time` | how long it took and where that is from: `measured`, `recorded`, `simulated` or `unknown`. `unit` is `cycles` when a design has no seconds |
| `ops` | `{"f32.vector.fma": 1000}`: operations by type, form (`scalar`, `vector`, `matrix`) and kind (`add`, `fma`, `dot`, `matrix`, `div`, `sqrt`, `special`). A fused multiply-add is two |
| `turns` | the same, in instructions. Only a processor's points have it |
| `slots` | what the instructions could have done with every lane on. A GPU's, when lanes were off |
| `ops_source` | `measured`, `counted`, `simulated`, `modelled` or `unknown` |
| `bytes` | `{level: {read, written, source, range, fetched_for_stores}}` |
| `whole_number` | whole-number instructions in ordinary registers. Most of them find addresses, so they aren't operations here |
| `beside` | instructions that take a floating-point unit and do no operation: shuffles, conversions, comparisons, constants |
| `at_least` | true when the recording was cut: everything is the least there was |
| `own` | limits that came with it: `{id, what, seconds, count, ceiling_source}` |
| `intensity`, `rate` | operations a byte at each level, and operations a second |
| `reading` | `{state, says, limits, steps, certain, uncertain, next, most}` |

`state` is `memory`, `arithmetic`, `limited` (by a limit of its own), `between` (40 to 75% of the closest ceiling), `waits` (less), `past` (above a ceiling, so a number is wrong),
`cut`, `untimed` or `unknown`.

**Bytes at a level** are the bytes that loads bring through it and the bytes that go back. At L1 they are what the instructions ask for. A line that is fetched only because a store missed is kept apart, in
`fetched_for_stores`: the measured ceilings leave it out too, as STREAM does.

## A ceiling

`{id, kind, cores, value, source, from, note}`, with `type`, `form` and `how` for `arithmetic`, and `level` and `mix` for `bytes`. `value` is operations or bytes a second. `cycle` is the same per cycle, for
ceilings that follow a core's clock. `source` is `measured`, `published` or `modelled`, and `from` says by what.

## The limits alone

`roofline_api.floors(doc, point=None)` is what the rest of the profiler calls to know the least time the hardware allows. `doc` comes from `roofline_api.make({"file": …, "function": …, "n": …})`,
`make({"answer": ID})` or `find(ID)`. It only ever gains fields. What it can't work out raises `roofline_api.Refused`, whose text says why.

| Field | What |
| --- | --- |
| `unit`, `time`, `time_source` | seconds (`s`) or `cycles`, and how long the point took, or null |
| `limits` | the closest first: `{id, kind, what, least, count, count_source, rate, rate_source, ceilings, certain, possible, notes}`. `kind` is `arithmetic`, `bandwidth`, `latency` or `whole` (the answer's own limit) |
| `least_range` | on a limit whose count or rate isn't one number: the least time at its lowest and its highest, or null. `least` uses the best run of the ceiling |
| `widest` | on the limit `arithmetic`: the least time of the same operations with the chip's widest instructions of each type, or null. `least` is for the instructions as they are, so scalar code can be near `least` and far from this. On `whole_number` it is null: which of that is work on data, and which finds addresses and counts turns, isn't told apart |
| `possible` | false when the limit is longer than the run itself, so the count or the rate is wrong. Never aim at one of these |
| `least`, `least_by` | the longest of the possible limits: the target |
| `certain_least`, `certain_by` | the same among limits whose count and rate were both counted or measured, or null |
| `unknown` | `{id, kind, why, nothing, source}` for each limit that isn't there. `nothing` is true when it is known to be none, or for latency known to be shorter than `least` even at its very most: count it as 0; `source` says whether that was counted or modelled, as it is for every level below L1. It is false when nobody knows. On hardware other than a processor latency is always here |
| `at_least` | true when the recording was cut: the real limits are higher |

Two limits come from beside the roofline, for one call of a C or C++ function (`sources/chains.py`):

- `latency`: turns of the innermost loops, counted, times the longest chain from one turn to the next, modelled with latencies measured on this chip. Turns that may
  overlap with what comes after the loop are left out. If less than 90% of the executed instructions are in loops without branches inside, it is in `unknown`.
- `whole_number`: whole-number arithmetic in ordinary registers, counted, at the chip's measured rate for additions.

Both rest on a performance core's costs. When the timed calls ran on an efficiency core (`cores` is `E1`, which happens on a busy Mac), `latency` is in `unknown` and
`whole_number` is left out.

## Points of your own

Counters of a card, or of a Linux machine, become a chart when written like this. `explorer.py roofline points.json` checks it and says what is wrong.

    {"chip": "gfx942", "title": "my kernel",
     "points": [{"id": "k", "name": "my kernel", "seconds": 0.0012,
                 "ops": {"f32.vector.fma": 2.0e9}, "ops_source": "measured",
                 "bytes": {"l2": {"read": 4.0e9, "written": 0, "source": "measured"},
                           "mem": {"read": 1.0e9, "written": 2.0e8, "source": "measured"}}}],
     "log": []}

`chip` is an id that `explorer.py roofline --ceilings ID` knows. Entries of `log` are points with a `start` in seconds.
