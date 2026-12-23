# Every form a program takes

**What this is for:** see each form your source is turned into on its way to the hardware, what each step changed, and which part of
one form became which part of the next. It is the same view for a CPU, a GPU, a Tensix core, a Python function or a circuit, so one page,
one command and one set of agent tools serve them all. `lower/lowering.py` checks a document; the tests of whatever makes one must run it.

A document is JSON:

| Field | Meaning |
| --- | --- |
| `format` | `1` |
| `target` | `{name, detail}`: what it was built for, and how |
| `subject` | `{file, function, digest}`: the source, with a digest of it |
| `forms` | list of `{id, title, kind, language, from, tool, command, text, origin, note}`, the source first |
| `steps` | list of `{form, name, changed, before, after, seconds}`: the passes that worked inside one form, in order |
| `links` | list of `{from, to, origin, pairs}`: which lines became which |
| `missing` | list of `{title, why, how}`: forms that exist but can't be shown here, and what it would take. An optional `after` is the id of the form it would come after, so it is listed there |

A **form** is the whole program in one language: C++, an abstract syntax tree, LLVM IR, PTX, SASS, bytecode, FIRRTL, Verilog. `from` is
the id of the form it was made from, or `null` for the source, so forms make a tree: one source can go to two chips. `kind` is one of
`source`, `expanded` (source after a preprocessor, or rewritten into source again), `tree`, `graph`, `ir`, `machine_ir`, `assembly`, `machine_code`, `bytecode`, `microcode`, `circuit`, `netlist`. `language` picks the
colouring. `tool` names the program and version that made it, and `command` is what to type to get it again.

`origin` says how far to trust a form or a link:

| | |
| --- | --- |
| `emitted` | the tool wrote it in the same build that made the final code |
| `rebuilt` | the tool wrote it in a separate build with the same inputs, which could differ |
| `recorded` | it was seen while the program ran |
| `decoded` | read back from the final code by a disassembler |
| `matched` | worked out by comparing, not said by the tool. Never shown as certain |
| `published` | copied from what the vendor has published; nobody here produced it. `note` says where from, and which version |

A published example was never made from the user's program. Its `from` is `null` or another published form, never one of the program's own, and a
page keeps it apart from them.

A **step** is a pass, such as an optimisation. `changed` says whether it changed anything; `before` and `after` are the text of the function
around it, or `null` when only its name is known. Keep the passes that changed nothing as names: "the vectorizer ran and did nothing" is an
answer. `seconds` is a number or `null`.

A **link**'s `pairs` are `[[a, b], [c, d]]`: lines `a` to `b` of `from` became lines `c` to `d` of `to`, counted from 1. Many to many is fine.
Take them from debug information or the tool's own locations (`emitted`). A line with no pair came from nowhere known: don't guess one.

**Nothing is left out in silence.** Most vendors keep some forms to themselves. Those go in `missing` with the reason, so a gap is never
mistaken for a step that doesn't exist.
