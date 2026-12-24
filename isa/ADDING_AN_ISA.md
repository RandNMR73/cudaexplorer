# Adding an instruction set

A set is a folder that is found by itself: `NAME/isa/` beside the others. Nothing in `isa/` changes, and nothing is registered. When yours loads, it is
on the page at `/atlas/`, in `python3 explorer.py isa`, and in the agents' tools.

There are two ways, and the first is enough for most hardware.

## 1. A file

Write `NAME/isa/ANYTHING.isa.json` (or `.isa.json.gz`) in the shape of [FORMAT.md](FORMAT.md). One file is one set; chips that share most instructions belong in one
set, with `chips` on what differs. Search, the page, reading bits, editing fields and links all work from the file alone.
[tests/sample/isa/toy.isa.json](tests/sample/isa/toy.isa.json) is a small one with units, threads, hidden state, rules and notes.

Keep the script that makes the file beside it, so that it can be made again.

## 2. A program

When there are too many instructions to write out, or a real assembler should read the lines, add `NAME/isa/book.py`. It is loaded under a name of its own, so
its files may be called anything; import them with `from . import x`, never by their bare name. It has:

| | |
| --- | --- |
| `sets()` | a list of `Set` objects. Needed |
| `SUFFIXES`, `listing(path, wanted, options)` | optional: what lines of a source file become, as FORMAT.md's listing. `wanted` is `[(line, share or None)]`. `options` may hold `flags`, `set`, and from a performance record `target` and `detail`. This is what links `explorer.py why` to the atlas |
| `measure(names)` | optional: time this computer's own instructions and save them |
| `differs()` | optional: rows of `{set, form, text, what, chip, measured, said, source}` where a stated time is far from a measured one |

```python
from isa_engine import Refused, Set      # the shared engine, under this name while a set loads

def sets():
    return [Set(document)]               # the same as a file, made here
```

Raise `Refused("a sentence that says what to do")` for what a person can put right. A subclass of `Set` replaces the methods that would need the whole document:
`ids`, `row`, `page`, `whole`, `form`, `of`, `facts` and `everything`; and `read`, `write`, `split` and `likely` when an assembler should do the work. `everything` is what the checker reads, so it
must give what the others give. [engine.py](engine.py) says what each returns, and [cpu/isa/book.py](../cpu/isa/book.py) does it for 28,000 forms.

Load quickly: every set loads when the first question comes. Do slow work once and keep the result in the folder.

## Before you call it done

    python3 isa/check.py NAME                       # every instruction and form against the format
    python3 isa/tests/test_isa.py                   # the shared parts, and every set found
    python3 explorer.py isa --isa NAME SOMETHING    # and look at /atlas/NAME

- **No time without a source.** The checker refuses it. `documented` is the vendor's word and needs `by`; `measured` is for a chip that ran it. A simulator's
  count is `simulated`. If nobody knows, leave the time out: the page says so.
- Give `ref` where a fact can be looked up: a file and line, or a page.
- Where two sources disagree, keep both, each with its `by`. Don't choose silently.
- Write the sentences yourself. Facts can be taken from a manual; its text can't. Add a source's licence to `THIRD_PARTY_NOTICES.md` when anything derived from it is kept here.
- Test against something that isn't your own code: an assembler, a second table, real binaries. Encodings that only agree with themselves prove nothing.
- An id is an address people keep. Don't change one.

## The SASS atlas

NVIDIA's instructions have an encyclopedia and atlas of their own (`/isa/`, `sass-isa/`), with more than this format holds. They stay as they are. To list them here too, a
`book.py` in a new folder could read `sass-isa/schemas/*/schema.json` and return one `Set`: `encoding` is `{"bits": 128, "order": "little"}`, the architectures are its `chips`,
operand fields map to `fields`, wait and barrier fields are ordinary fields of each form, and latency rules become `times` and `rules`. `ref` can point at the encyclopedia's page.
It would only read those files. Nobody has built or tried it.
