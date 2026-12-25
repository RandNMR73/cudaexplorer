# Chip facts

One file a chip: `chips/ID.json`. The page at `/chips/`, `python3 explorer.py chips` and the agents' `chip` tool show every file here; none of them knows a chip by name. Check yours with `python3 chips/check.py ID`.

```json
{"id": "toy_one", "name": "Toy One", "maker": "Toys", "kind": "cpu", "page": "/cpu/", "about": "One sentence.", "isa": "toy",
 "units": [{"id": "core", "name": "Core", "parent": null, "count": 4, "about": "What it does, in a sentence.", "find": "unit:math"}],
 "facts": [{"unit": "core", "name": "Load latency", "value": 4.0, "unit_of": "cycles", "kind": "measured", "source": "python3 explorer.py ask 'ldr x0, [x1, x0]'",
            "spread": [3.9, 4.1], "when": "2026-12-23", "on": "Toy One", "note": "", "instructions": ["toy/LOAD"]}],
 "curves": [{"unit": "core", "name": "Load latency by size", "x": "bytes", "y": "cycles", "points": [[16384, 4], [32768, 4.1]], "kind": "measured", "source": "…", "when": "…", "on": "…"}]}
```

| Field | What it holds |
|---|---|
| `kind` of a chip | `cpu`, `gpu`, `accelerator`, `microcontroller` or `design` |
| `page` | The explorer's page for this hardware, such as `/tt/`, or null |
| `parent`, `count` | Another unit's id, or null for the chip itself, and how many there are in that parent. `count` is null when it isn't known |
| `unit` of a fact or curve | A unit's id, or null for what is true of the whole chip |
| `value` | A number, text, or null when it isn't known. A number needs `unit_of`, unless it is a plain count |
| `kind` of a fact | `measured`, `documented`, `modelled` or `unknown` |
| `source` | A link, a file in this repository, or the command that measured it |
| `spread`, `when`, `on` | For what was measured: the lowest and highest it came out, the day, and the chip it ran on. Where the day wasn't kept, `when` is `before` and a day. `spread` may be null if `note` says why. In `memory`, `pipeline` and `work` a documented number may have `on` too, when it is about another chip with the same core: every page and command shows it beside the number |
| `level` | Optional. `LEVEL.FIELD`, such as `p_l2.latency`, where a memory level states the same thing: its value and source are then shown here too, and this one's own goes into the note |
| `note` | What a reader should know. An unknown fact says here why it isn't known |

Optional, for links into the [instruction atlas](../isa/FORMAT.md): `isa` on the chip (a set's id), `find` on a unit (a search in the atlas), `instructions` on a fact (`SET/ID`). A curve may have a `series`, the name of its line: curves with the same `unit` and `name` are drawn together. It may also have a `note`.

## Memory levels and the parts of a core

Two more lists, both optional. They show on the page below the units, and in the terminal and the agents' tool.

| List | What it holds | Its fields |
|---|---|---|
| `memory` | Every cache, address cache, buffer, scratchpad and main memory, each with the level asked `next` | [cache/FORMAT.md](../cache/FORMAT.md), with `start` |
| `pipeline` | Every part an instruction goes through, from fetch until it is gone | [core/FORMAT.md](../core/FORMAT.md), with `cores` and `work` |

Each value in them is `{"value", "unit", "kind", "source"}`, by the rules above. `chips/check.py` checks what they share: ids, `next`, kinds, sources, days. Where the folders `cache/` and `core/` are here, their own checkers are asked too. What `cache/chips/ID.json` and `core/chips/ID.json` say of the same chip is joined in.

`die` on a chip is the id of the file of the die it is made from, such as `die-m3`. Each of the two pages then links to the other. `notes` is a list of sentences about the sources.

## Rules

- Every fact has a kind and a source.
- Not known is a fact too: `value` null, `kind` `unknown`, and a `note` saying why. Then nobody takes a gap for a zero.
- Two sources that disagree are two facts with the same name.
- Nothing measured on one chip is shown for another: `on` names this chip.
- Write descriptions in your own words. Don't copy a manual.
