# Memory levels of a chip, and the simulator

A chip's levels, from the closest to the program out to main memory, as a list named `memory`. It stands in `chips/ID.json` beside `facts`, or alone as
`{"id": ID, "name": …, "memory": […], "curves": […]}` in `cache/chips/ID.json`; where both have a level, the second wins. Check a file with
`python3 cache/check.py [ID]`. The page and `python3 explorer.py cache --chip ID` show whatever is there; neither knows a chip by name.

```json
{"id": "l1d", "name": "First data cache", "kind": "cache", "next": "l2", "count": {"value": 4, "unit": "", "kind": "documented", "source": "…"},
 "shared_by": {"value": 1, …}, "size": {"value": 128, "unit": "KB", "kind": "documented", "source": "sysctl hw.perflevel0.l1dcachesize"},
 "line": {"value": 128, "unit": "bytes", …}, "ways": {"value": 8, "unit": "", "kind": "measured", "source": "python3 cache/measure.py ways", "spread": [8, 8], "when": "2026-12-23", "on": "Apple M3"},
 "replacement": {"value": null, "kind": "unknown", "source": "not looked for"}, "about": "One plain sentence."}
```

| Field | What it holds |
| --- | --- |
| `kind` | `cache`, `tlb`, `buffer` (a small store in front of slow memory), `scratchpad` (memory the program fills itself: it never misses), `main` |
| `next` | the id asked when this level doesn't have it, or null. Two kinds of core can lead to the same one |
| `count`, `shared_by` | how many there are on the chip, and how many units (cores, warps) share one |
| `size`, `line`, `sector`, `ways`, `sets` | `unit` is `bytes`, `KB`, `MB` or `GB`, in steps of 1024; for a TLB `pages`, with the page as its `line`. `ways` may be `"full"`. Two of size, ways and sets give the third |
| `banks`, `latency`, `bandwidth`, `misses_in_flight` | shown, not simulated |
| `write` | `back` or `through` |
| `allocate` | true when a write that misses brings the line in, false when it only passes by |
| `inclusive` | true: a line dropped here leaves the levels above too. false. Or `"exclusive"`: it holds only what the level above dropped |
| `replacement` | `lru`, `tree-plru`, `fifo` or `random` |
| `coherent` | false when other units' writes don't reach this cache, as in many GPUs. Left out means true |
| `holds` | `instructions` for a cache the program's data never enters |
| `for` | on a TLB: the id of the level its units start at, on a chip with several kinds of core |

Beside `memory`, a file may have `start`: what to call each way in and the level it leads to, such as `{"Performance core": "p_l1d", "Efficiency core": "e_l1d"}`. Without it,
every level that no other one asks is a way in, by its own name.

A value that depends on something has `to`, its other end: `"value": 18.5, "to": 25.2` is from 18.5 to 25.2, and the note says on what it depends. `spread` is another thing: how far
the samples of one and the same case lie apart. `cases` tells apart what the program can't choose, such as cores nearer to a cache and farther from it: a list of `{"on", "value", "to"}`.
The sum of waits is then given from end to end, and for each case.

Every value is `{"value", "unit", "kind", "source"}` with `kind` one of `measured`, `documented`, `modelled`, `unknown`. Measured ones add `spread`, `when`
and `on`. A field left out means nobody looked; `unknown` says in `source` or `note` why. A chip with no caches lists its scratchpads and main memory, and that
is what is drawn. `by` names an author who isn't the maker, and `weak`: true marks a number from a forum or the press, as in core/FORMAT.md.

## The simulator

```python
import model                       # cache/model.py, Python 3.9, nothing to install
got = model.run(memory, accesses, enter=None, regions=(), coherent=True)
```

`accesses` is anything that gives `(time, unit, address, bytes, "r" | "w" | "a", site)` in the order it happened. `unit` is a core, wave or warp, by number.
`site` is yours: an instruction, a line of code. `regions` is `(name, first, after the last)` for each array. `enter` says at which level a unit goes in, on a
chip with several ways in: `"p_l1d"` for all, or `{0: "p_l1d", 1: ("e_l1d", 0)}`.

For each level it gives `accesses`, `hits`, `misses` and `reasons`; the same for each site and region; `sets` with accesses, misses and conflicts of every
set; `fetched` and `used` bytes; `bytes_in` from the next level and `bytes_out` to it; and `over_time`, how many lines each region holds.

| Reason | Meaning |
| --- | --- |
| `first` | this cache never had the line or sector |
| `taken` | another unit wrote to it. `false_sharing` counts those where the other wrote only bytes this access doesn't read |
| `pushed` | an inclusive level below dropped it |
| `conflict` | a cache of this size where any line may go anywhere, dropping the one unused longest, would have had it |
| `capacity` | that one wouldn't either |

`conflict` counts misses one by one. `lucky` counts the opposite, hits that the comparison cache would have missed: subtract it for the net cost of the placement.
A TLB also has `near`: the times it lacked the page of an access that a cache then answered. `ever_dropped` says whether a level dropped a line at all, `rule_known` whether its
`replacement` is one the simulator knows; if not, the oldest goes. `cpu/caches.py` then runs the call a second time with a line drawn at random (always the same draw) and puts
those counts beside the others as `random`, so that a page can show both ends.
Where the ways aren't known, `conflicts_known` is false and no conflict is counted. `left_out` says in words what the numbers don't cover: **show it**. A result is always
`modelled`, also when the addresses were measured.

A level whose size or line isn't known is passed over, and named in `left_out`. A write that passes by a cache which doesn't keep it counts as `passed`, not as a miss.

`python3 -m unittest cache/tests/test_model.py` checks each reason and rule on cases worked out by hand, and all counts of 150 random traces against a second simulator written separately.
