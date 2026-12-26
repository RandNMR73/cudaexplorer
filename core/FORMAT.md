# Inside a core: the parts of a chip's pipeline

Every part an instruction goes through, from fetch to the end, as a list named `pipeline`. It stands in `chips/ID.json` beside `facts` and `memory`, or alone as
`{"id": ID, "name": …, "cores": […], "pipeline": […], "work": […], "curves": […]}` in `core/chips/ID.json`; where both have a part, the second wins field by field.
Check a file with `python3 core/check.py [ID or FILE]`. The page and `python3 explorer.py core ID` draw whatever is there; neither knows a chip by name.

A CPU, a GPU and a Tensix core all fit. Say what your chip has, and leave out what it hasn't.

```json
{"id": "p_rob", "core": "p", "stage": "middle", "name": "Retire queue", "kind_of": "queue", "next": ["p_retire"],
 "size": {"value": 320, "unit": "groups", "kind": "documented", "by": "Dougall Johnson", "source": "https://…",
          "others": [{"value": 316, "unit": "groups", "kind": "measured", "source": "python3 core/measure.py groups", "spread": [315, 318], "when": "2026-12-23", "on": "Apple M3"}]},
 "packs": {"value": 7, "unit": "instructions", "kind": "measured", "source": "…", "when": "…", "on": "…"},
 "held": ["renamed", "retired"], "takes": ["all"], "about": "One plain sentence."}
```

## A part

| Field | What it holds |
| --- | --- |
| `id`, `name`, `about` | `about` is one plain sentence, in your own words |
| `core` | which kind of core it is in, by an id from `cores`: `[{"id": "p", "name": "Performance core", "about": …}]`. Left out on a chip with one kind |
| `stage` | `front` (until an instruction is known), `middle` (until it has its place and registers), `back` (until its result is there), `end` (until it is gone) |
| `kind_of` | `width` (so many a cycle go through), `queue` (holds instructions for a while, and stops the core when full), `unit` (does the work), `predictor`, `table` (remembers something: a cache, a TLB), `rule` (what is joined, removed or refused) |
| `next` | ids of the parts it hands on to. The drawing follows them |
| `within` | the id of the queue whose places these are, for a limit on some of them. It is drawn inside that queue |
| `count` | how many of this part one core has |
| `shared_by` | how many cores, or threads, share one |
| `size` | places in a queue, entries of a predictor or table |
| `width` | how many a cycle. On a queue: how many may leave it in one cycle |
| `packs` | how many instructions one place can hold, when that is more than one |
| `jumps` | on a `width`: how many taken jumps one cycle's group can run across. Left out: no limit |
| `latency` | cycles: through a unit, of a miss in a table, of a wrong guess |
| `rate` | how many one unit starts a cycle; 0.5 is one every second cycle |
| `takes` | classes of work that go through it, or `["all"]` |
| `held` | for a queue: `[from, until]`, when a place is taken and when it is free again. The moments are `fetched`, `decoded`, `renamed`, `issued`, `done`, `retired`, `written` (a store has reached the cache). `["issued", …]` is a queue an instruction needs a place in before it starts: until then it waits in its scheduler |
| `order` | on a queue: `"in"` when only its oldest may leave. On a core, in `cores`: `"in"` when no instruction starts before all earlier ones have. Left out: out of order |
| `rewrite` | on an in-order core, in `cores`: `"waits"` when an instruction that writes a register waits until the last one to write it is done. Left out: it doesn't wait |
| `whole` | on a `width`: true when a cycle's group enters whole or not at all, so one instruction without a place holds up all of them |
| `per` | what one of it belongs to when that isn't the core: `thread`, `warp`, `wave`, `subcore` |
| `saves` | for a rule that joins two: `"place"` when the pair takes one place at decode, `"unit"` when it takes two and only the work is one. A case whose text ends in `, when it jumps` takes one place, for a branch that jumps. A joined branch still holds a place in a queue that takes only branches |
| `cases` | for a rule: `[{"text": "cmp + b.eq", "says": "joined", "kind", "source", "note"}]`, with `says` one of `joined`, `removed`, `kept`, `unknown` |

Registers that can be renamed are a `queue` that `takes` the classes that write one, with `"held": ["renamed", "retired"]` and a `file`: `int`, `fp`, `flags` or a name of yours.
What counts is how many are free for work in flight, not how many exist: say which in `note`.

A core whose fetching runs ahead of its decoding has a queue between them, `"held": ["fetched", "decoded"]`, and the `width` before it. Without one, a taken jump ends the cycle's group.
A `predictor` or `rule` that takes `["jump"]` and has a `width` says how many taken jumps a cycle; one with `guess` in its id and a `latency`, what a wrong guess costs, counted from where the branch is worked out: the model adds what the branch waits for itself.

A `rule` whose id ends in `_change` says what a rightly guessed branch costs that has lately gone the other way: `latency`, how much later what follows it comes, and `size`, for how many turns.

## Values

`count`, `shared_by`, `size`, `width`, `packs`, `latency` and `rate` are `{"value", "unit", "kind", "source"}`, with `kind` one of `measured`, `documented`, `modelled`, `unknown`.

- `measured` adds `when`, `on` and `spread` (lowest, highest), and `curve`, the `name` of a curve that shows it.
- `documented` by somebody other than the maker adds `by`, the author. Measured by them on a sister chip with the same core: `on` says which, such as `"Meteor Lake, same Redwood Cove core"`, and it is shown beside the number. A page about the core and no chip: `"the core in general"`. Only what is inside the core may come from a sister chip.
- `unknown` has `value` null and says why in `note`. A field left out means nobody looked.
- `least`: true when the real number may be higher, `most`: true when it may be lower. "At least 9" is not 9.
- `weak`: true for a number from a forum or the press. It is marked wherever it is shown. A weak size never stops the model: the result says it was left out. A model that rests on a weak width or latency says so.
- `others` keeps every value that disagrees, or agrees, each a value of its own. The first one is what the model uses. Never average two.

## Classes of work

A case about two instructions becomes a rule for an in-order core (`core/pairs.py`) once it names them: `first` and `second`, lists of classes or `["all"]`. `first_like` and `second_like` are patterns
their text must match too, `both` says that it holds in either order, and `only` says in words what else it depends on. `kept` refuses the pair. A pair that is open, weak or has an `only` starts,
and the result says so.

`work` says what each class costs: `[{"id": "mul", "core": "p", "name": "Multiply", "latency": {…}, "rate": {…}, "example": "mul x0, x1, x2"}]`, with `rate` for the whole core.
`holds` is how many cycles one of this class keeps its unit, when that isn't what the unit's own `rate` says: a double-precision multiply on a unit that starts a single-precision one every cycle.
The model doesn't work it out from `rate` here, because a class can also be slow for another reason than its unit.
`late` is how many cycles later than the rest the number added may come, for a multiply-and-add.
`feeds`, for an in-order core: users that get this class's result at another time than `latency` says: `[{"to": ["store"], "as": "data", "latency": {…}}, …]`, counted from its start, so 0 is the same cycle.
`as` is `data` or `address`, the two inputs of a load or store; every input of another class is `data`. Left out: both. The first line that fits counts, and `latency` for everybody else. An out-of-order core doesn't read it yet.
`later` on such a line, `{"value", …}` too: a user that starts too early to have had the result `later` cycles after the feed gives its own results that many cycles later, by its
`latency` and by every feed. That is a late adder: an add can start with the one it needs, but then its result comes a cycle later.
Use these ids where they fit, and add your own where they don't: `int` `shift` `flags` `mul` `div` `bits` `branch` `jump` `load` `store` `fp` `fdiv` `simd` `crypto` `move` `zero` `nop` `atomic`,
and for a GPU or a matrix engine `math` `matrix` `memory` `texture` `sync` `pack` `unpack`.

Two more classes say what a load costs when an earlier store of the loop wrote what it reads: `handover`, from the store's end to the load's; and, on a core that can do it by
renaming, `handover_later`, for a load that is renamed in a later cycle than its store.

## Curves

`{"part": "p_rob", "name": "Loads that fit", "x": "instructions between", "y": "cycles", "points": [[8, 412.0], …], "series": "Performance core", "at": 316, "kind", "source", "when", "on", "note"}`.
`at` marks the step that was read off. A size read from a curve should keep the curve: it is the evidence.

## A program on it

A file with `"programs": "arm64"` at the top lets the CPU page and `explorer.py cycles` follow ARM code through the chip. Say it only once the model has been compared with the real chip: until then it is drawn, and no program runs on it.

`core/model.py` runs a loop through the parts of a CPU core, one cycle at a time. It reads `width` parts, every `queue` with `held` and a known `size`, every `unit` with `takes`, and `work`.
A part whose size isn't known never stops the model, and is named in the result's `left_out`: **show it**. What it says is always `modelled`. Other kinds of chip are drawn, and get their
own model from whoever knows how they work.

```python
got = model.run(chip, "p", program, turns)      # core/model.py, Python 3.9, nothing to install
```

`program` is a list of `{"class", "uses", "defs", "latency"?, "holds"?, "place"?, "text"?}` in program order, for one turn. `holds` there counts for that instruction alone, such as a load of
eight registers. A unit whose `count` isn't known is taken as one, and `left_out` says so when instructions waited for it. The result:

| Field | What it holds |
| --- | --- |
| `slots` | each place of the narrowest `width` in each cycle: `used`, or lost to one of the causes below. They add up to cycles x width, always |
| `queues` | for each queue how full it was in every cycle, its most, and how many cycles it stopped the core |
| `first` | the queue that stops the core first, and in which cycle |
| `life` | for each instruction the cycle of each moment, and the reason for every wait |

| Cause | Meaning |
| --- | --- |
| `front:ID` | nothing came from the front end, held up by this part (`front:jump`: the rest of the group after a taken branch) |
| `guess` | the front end was on a wrong path, or getting back from it |
| `back:ID` | this queue was full. `because` says what its oldest instruction was waiting for: a unit, a result, or a level of memory |
| `wait:result`, `wait:unit` | on an in-order core: the next instruction needs a result that isn't there, or a unit that is taken |
| `wait:pair` | on an in-order core: it can't start in the same cycle as one before it (`core/pairs.py`, where a chip's rules for that are known) |
| `unexplained` | the measured time that the model has no cycles for. Only there when the loop was measured too |
