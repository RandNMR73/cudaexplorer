# One instruction set

**What this is for:** one atlas for any hardware that has instructions. A person or an agent looks up an instruction the same way on a CPU, a
Tensix core or something not built yet: its forms, its bits, what it reads and writes, how long it takes, what order it must keep, and where each
number comes from. Nothing here assumes a word size, registers, flags, or that one chip stands for all.

A set is one document in this shape. A folder can hold it as a file, or make it as it is asked for ([ADDING_AN_ISA.md](ADDING_AN_ISA.md)).
`python3 isa/check.py NAME` checks either. A key that isn't described here is a mistake, so a misspelt one is found. Leave out what you don't know:
the page then says it isn't known. Never write 0 or a guess.

## The set

| Field | Meaning |
| --- | --- |
| `format` | `1` |
| `id`, `title` | `id` is in links and never changes; `title` is what people call it |
| `aliases` | optional: other names a person may type to choose it |
| `about` | one sentence |
| `chips` | list of `{id, title, detail, here}`: the chips told apart, the usual one first. `here` is true for the one in this computer |
| `encoding` | `{bits, order}`: `bits` is the size of every instruction, or `null` when it varies; `order` is `little` or `big`, how a word sits in memory |
| `sources` | `{key: {title, url, version, licence, detail}}`: everything facts were taken from. `by` elsewhere is one of these keys |
| `units` | optional list of `{id, title, about}`: the parts of the chip that carry instructions out |
| `states` | optional list of `{id, title, about}`: what instructions read and write besides operands you can see, such as flags, a register file or a configuration |
| `times` | optional `{id: {title, unit, about}}`: kinds of time beyond the three below |
| `notes` | optional `{id: {title, about}}`: the subjects of `notes` below |
| `kinds` | optional list of the groups in `kind`, in the order to show them |
| `try` | optional list of `[query, what it shows]` for the start page |
| `home` | optional: where this hardware's own explorer is, such as `/cpu/` |
| `caveats` | optional plain sentences that hold for the whole set |
| `instructions` | the list below |

## An instruction

| Field | Meaning |
| --- | --- |
| `id` | its name as written, unique in the set. Its link is `/atlas/SET/ID`, so it never changes. Letters, digits and `_ . + - :` |
| `say` | one sentence: what it does. `""` when nobody has written one yet; the checker counts those |
| `kind` | its group, such as `multiply and add` |
| `detail` | optional longer text; a blank line starts a paragraph |
| `also` | optional list of `{id, say, code}`: other names for part of it. `code` is an example's bytes |
| `unit`, `issued_by` | optional lists: the units that carry it out, and the threads or cores that can issue it |
| `absent` | optional list of the chips that don't have it |
| `forms` | the list below, at least one. The usual one first |
| `state`, `times`, `rules`, `notes`, `code`, `near` | optional lists, below. Here they hold for every form |
| `by`, `ref` | optional: the source, and where in it (a page, a line, an address) |

## A form

One way to write or encode it. Two sources that split the same bits differently are two forms, each with its `by`; so are two chips that do, each `absent` on the other.
When a word fits several forms, the one with most fixed bits is meant, then the one listed first.

| Field | Meaning |
| --- | --- |
| `id` | unique in the set |
| `text` | an example, as an assembler or a programmer would write it |
| `code` | the example's bytes in hex, in memory order. Optional where the fields say enough: fixed fields as they are, the rest 0 |
| `fields` | for a set with a fixed size: the list below. Bits in no field are shown as unused, or as `fixed` says |
| `parts` | for one that varies: list of `{name, code, order, say, fields}`, first to last, whose `code`s join up to the form's. Bits are numbered in that part alone |
| `fixed` | optional `{mask, value}` as hex words: bits that must be so, besides those of fixed fields |
| `needs` | optional list of what a chip must have, such as an extension. `{any: [...]}` means one of them is enough, and `a+b` that both are |
| `here` | optional: whether this computer's chip has it |
| `width`, `acts` | optional: how many bits of data it works on, and any of `load`, `store`, `branch`, `barrier`, `privileged` |
| `absent`, `state`, `times`, `rules`, `notes`, `code_from`, `near`, `by`, `ref` | as for an instruction, for this form only |

**A field** is `{name, low, width}`, or `{name, bits}` with each bit's number, highest first, when they aren't side by side. Bit 0 is the lowest. Also:
`fixed` (its only value; it then helps to tell what an instruction is), `values` (`{"0": "what 0 means"}`), `signed`, `inverted` (stored with every
bit flipped; values here are the ones meant), `means` (this example's value in words), `say`, and `chips`. This alone is what the page needs to edit it.

## What the lists hold

Every entry of these lists may have `chips`, a list of the chips it is about, and `by` and `ref`. Without `chips` it holds for all of them.
**An entry that names a chip replaces, for that chip, the one for all that is otherwise about the same thing:** the same `name` and `how`, `id`, `after` and `before`, or
`what`, `input`, `output`, `where`, `when` and `source`. So write what is equal once, and only the differences again. To say a chip has none, give it a `null` with a `why`.

**`state`**: `{name, how, implicit, when, role}`. `how` is `read`, `write` or `both`. `implicit` is true when it isn't written in the line. `when` is a condition
in words. `role` is `address` for something only used to find memory.

**`times`**: `{what, value, source}` and more:

| Field | Meaning |
| --- | --- |
| `what` | `latency` (from an input to the result), `every` (how long until the next one can start; 0.25 is four at a time), `uops` (pieces it is split into), or an id from the set's `times` |
| `value` | a number, or `null` with a `why` |
| `high` | optional: it varies from `value` up to this |
| `bound` | optional: `most` when the true number is at most `value`, `least` when it is at least that |
| `text` | instead of `value`, when the source gives words |
| `unit` | `cycles` when left out |
| `input`, `output` | optional: which input a latency counts from, and to which output |
| `where`, `when` | optional: the kind of core, and the case (`other numbers`) |
| `spread` | optional: how far repeated runs differed, 0.1 for 10% |
| `why` | optional: what the number leaves out, or why there is none |
| `source` | as below. **A time without one is refused** |

**`rules`**: what must be kept in order: `{after, before, effect, need, say}`. `after` and `before` are instruction ids or words. `effect` is what happens when `before` comes too soon:
`stalls` (the hardware waits, so it is safe), `old` (it reads the old value), `undefined`, or `hangs`. `need` is what to put between, in words.

**`notes`**: `{id, verdict, level, say, evidence}` on a subject from the set's `notes`, such as how faithfully a simulator carries it out. `verdict` is one or two words; `level` is
`good`, `partly`, `bad` or `unknown`; `evidence` is what the verdict rests on.

**`code`**: source that becomes it: `{say, lines, needs}`. `say` is the source; `lines` is everything it became, when that is more than this one instruction; `needs` is a header or option.
On a form it is called `code_from`, since `code` is its bytes. Each form shows its own first, then its instruction's.

**`near`**: the nearest in any set: `{set, id, close, say, text}`. `close` is `same`, `near` or `partly`, and `say` is why it isn't the same. `text` is a line to open there.

## Where a number comes from

`source` has the words of [perf/FORMAT.md](../perf/FORMAT.md) and one more:

| `source` | |
| --- | --- |
| `measured` | timed on that chip |
| `sampled`, `translated`, `simulated`, `recorded` | as there |
| `modelled` | from a tool's table or a calculation. Nothing ran |
| `documented` | the vendor's own statement. Nobody here checked it |

They are never mixed: the page shows each under its own heading, and a search says which it used. `by` then says which table, run or document.

## Two smaller documents

**A line** is one real instruction taken apart: `{set, id, form, text, code, fields or parts, state, rest}`, with a `value` in every field and the form's `fixed`. `id` is `null` when the
bits are no known instruction, and `bad` then says so. `rest` is any bytes that follow.
`others` is what the same line or bytes are on a chip that doesn't have this form, or in another set: `{set, id, form, text, code, say}`.

**A listing** is what lines of a source file became: `{set, file, how, note, lines: [{line, source, share, rows: [{times, text, id, form, say, brief}]}]}`.
`brief` is `{chip, latency, every, uops, bound, source}`: a form's times in one row, with `bound` as `{latency: "most"}`. It is the longest latency, and for a load the one from its address.
