# Adding a kind of hardware

For an agent or a person. You write one folder; the command, the agent tools, the editor view and the grading find it by themselves,
and you change no file outside it.

    python3 perf/check.py --new NAME      # makes perf/backends/NAME/
    python3 perf/check.py NAME            # lists what is still missing; run it until it says "complete"
    python3 perf/check.py NAME --grade    # runs your planted programs and grades the backend
    python3 perf/check.py NAME --grade --answers FILE    # the same with programs from elsewhere; FILE is like cases.json and lies beside them

## What you write

`perf/backends/NAME/backend.py`:

| Name | What it is |
| --- | --- |
| `TITLE` | what a person calls it |
| `SUFFIXES` | the files it takes, such as `(".cu",)` |
| `ready()` | a `Ready`: can it run here now, and if not, what to do. It must be quick, and must not start, install or bill anything |
| `targets()` | the chips it can explain, the usual one first, each with where its numbers come from |
| `why(request)` | the record in [FORMAT.md](FORMAT.md) |
| `DEPTHS` | how deep it goes, for which processors, and the tests that back it. See "How deep it goes" |
| `ASKED` | optional: files it takes only when named with `--on`, for a suffix that belongs to other hardware |
| `mine(path)` | optional: `True` or `False` when what is in a file shows whether it is yours, for a suffix that other hardware takes too, and `None` when it doesn't |
| `PROGRAMS` | `True` once `why` also takes `request.command`: a whole program, in any language, run as the person would run it. See below |
| `ONCE` | `True` when `why` starts a command only one time, always or when `request.options["once"]` is set. Without it `--once` is refused, so that nobody's program sends or charges twice by surprise |
| `ENERGY_NEEDS` | what it would take to know the energy here, in words. An answer without `energy` then says so instead of nothing |
| `OWN_ENERGY` | `True` when a program's energy is what the system counts for its process, as on a Mac's processor. A goal then reads it at every timing. Without it a goal takes the energy from your answers |
| `RUNS` | `2` when `why` normally starts a command twice, so that `hardware` can say so |
| `DEFAULT` | `True` for the one that runs any program of this computer: `why --run` without `--on` goes there. Never for hardware that a program must be written for, or that costs money |
| `FLAGS` | `True` when `why` takes the compiler's flags in `request.options["flags"]`, and `request.options["record"]`. Without it `--flags` and `--record` are refused rather than ignored |
| `LANGUAGES` | what you know of each source language: `[{"name": "Rust", "state": "proven", "note": ""}]`. `state` is `proven` (a planted program in it passes the grade), `untested` or `no`, with a note that says why not |
| `prove(slow, fixed, case)` | optional, needed for the grade: an interleaved A/B of two files, as `{ratio, low, high}`, new cost over old |
| `closer(kept)` | optional: where a saved answer's work can be seen more closely, as `[{text, command, page}]`, `page` being an address in the explorer or `None`. It prints and runs nothing; `cuda` has one |
| `look(record, ask)` | optional: single cycles of a run that the backend kept, for the agent tool `look`; `rtl` has one |

`perf/backends/NAME/planted/`: ordinary programs with one known main cause each, and `cases.json`:

    [{"file": "sum.c", "function": "sum", "cause": "dependency", "fixed": "sum_fixed.c", "held_out": false}]

`cause` is `compute` for a healthy program. Write the held-out ones before you tune, and don't look at their results while tuning.

A planted program in another language, or one started as a whole, has `run`: `{"file": "sum.py", "run": ["python3", "./sum.py"], ...}`. Words that
start with `./` are files in `planted/`.

## How deep it goes

`python3 explorer.py hardware NAME` answers for any processor, also one nobody here has heard of. It takes its claims from the backends:

    DEPTHS = [{"depth": 4, "names": r"\bwormhole\b", "state": "untested", "can": "causes by core and kernel", "cannot": "no cause was confirmed on a card",
               "do": "the command", "next": "the exact step that would take it deeper", "proof": ["perf/backends/tt/tests/test_tt.py::Real.test_blackhole_matmul_and_the_other_clock"]}]

| Depth | What it needs | What it gives |
| --- | --- | --- |
| 1 | that programs run on it, here or where a recording is made | time, waits, hot functions |
| 2 | a file from the maker's tool or in a common format | the same, and the causes the file can support |
| 3 | a compiler that knows it, and an emulator where there is one | instructions, modelled cycles, counts; no times |
| 4 | a backend for its own counters | causes, by line |
| 5 | published or measured facts, in `chips/` | what is inside it |

- `names` is a pattern for the name in small letters. `names: ""` with `for: ("linux",)` or `("topdown",)` covers every processor that `perf/processors.json` says that of.
- `needs` is optional: what somebody must have or do first. A way with `needs` is shown, but isn't counted as what works today.
- `state` is `measured` (a graded run on that very chip), `simulated`, `recorded` (real files were read), or `untested`. Name only the chips it is true of, and give others a row of their own.
- `perf/tests/test_depths.py` and `perf/check.py NAME` fail when a claim has no test, says `measured` without planted programs and a measured target, or doesn't say what it can't do.
- A kind of processor without a backend goes in `perf/processors.json`: what it is, and what its maker's tool can save. A name in neither still gets depths 1 to 3, with what each needs.

## Any language

The aim is that any code that can run on the hardware can be explained, not only the language you started with. So measure the program that runs,
not the source you were given:

1. **Watch the machine code.** Attach to, or start, the program and count or sample what the hardware runs. That works the same for C, Rust,
   Python, a framework or a binary without source.
2. **Get back to the source from what the compiler left**: debug line tables, a JIT's map of its code, or the operation names a framework
   records. Each `lines` entry has its own `file`, so one record can hold many files and languages.
3. **Without any of that, still answer.** Give the causes and the hottest addresses or operations, and a caveat that says how to build with line
   information. Never make up a line.
4. **Name both levels** for a language that runs on another: the Python line, and the native function it spent its time in.
5. **Building is separate.** A file and function is a convenience for languages you know how to build. A command needs no such knowledge.

A program run by command gets no changes, no made-up inputs and no sandbox: it is the person's own program, and it can read, write and send
whatever it normally does. Run it as few times as you can, say how many in `caveats`, and pass its exit code on as an error when it fails.

## Every kind of wait

For a whole program, account for all of the time, not only the time on the hardware. Record what each thread or queue was doing (running, ready
but without a core, or blocked and on what), and put the calls it blocked on in `operations`: network, disk, locks, page faults, copies,
collectives, child processes. Follow the wait to its end: a main thread waiting for a worker that waits for a server is `network`, not `sync`.
Time nobody can name is `unexplained`. Test it with planted programs whose delay you control, such as a server on this machine that answers
after exactly 50 ms, and check that a slow call hidden behind useful work isn't blamed.

## The order that works

1. **Find what the hardware itself can tell you**: counters, stall samples, a timeline. Read the vendor's current documentation, not
   your memory of it, and note the version.
2. **Test the counters before trusting them.** Write a loop whose answer you know (exactly one miss a load, exactly one mispredicted
   branch in two) and check the counter agrees. Many are misnamed, count speculative work, or can't be read together.
3. **Measure what each event costs** on that chip with loops, so a count becomes time.
4. **Find the limit**: the most arithmetic, and the most bytes from each level of memory, that a loop can reach.
5. **Split the time into causes** from evidence. What is left over is `unexplained`; leave it there.
6. **Break it down by unit** (cores, SMs, tiles) and by line.
7. **Predict, then prove**: give the advice a range before running the fixed version.
8. **Give the energy**, if the hardware has any count of it: `energy.of(...)` with a total, its kind and what it covers is enough. If it has none,
   `energy.unknown(...)` says what would be needed. See "Energy and power" in [FORMAT.md](FORMAT.md).

## Rules

- Say where every number comes from. A model or a simulator is never a measurement.
- If running costs money, put it in `Ready.cost`. The tool then refuses to run until a person has agreed.
- Use a shared cause name with your hardware's own word in `detail`.
- Keep saved tool output in `NAME/tests/`, so the tests run on a computer without the hardware.
- Put nothing about your hardware outside your folder. If you need to, the shared part is wrong: fix that instead.
