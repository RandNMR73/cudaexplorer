# Adding a kind of hardware

For an agent or a person. You write one folder; the command, the agent tools, the editor view and the grading find it by themselves,
and you change no file outside it.

    python3 perf/check.py --new NAME      # makes perf/backends/NAME/
    python3 perf/check.py NAME            # lists what is still missing; run it until it says "complete"
    python3 perf/check.py NAME --grade    # runs your planted programs and grades the backend

## What you write

`perf/backends/NAME/backend.py`:

| Name | What it is |
| --- | --- |
| `TITLE` | what a person calls it |
| `SUFFIXES` | the files it takes, such as `(".cu",)` |
| `ready()` | a `Ready`: can it run here now, and if not, what to do. It must be quick, and must not start, install or bill anything |
| `targets()` | the chips it can explain, the usual one first, each with where its numbers come from |
| `why(request)` | the record in [FORMAT.md](FORMAT.md) |
| `prove(slow, fixed, case)` | optional, needed for the grade: an interleaved A/B of two files, as `{ratio, low, high}`, new cost over old |
| `look(record, ask)` | optional: single cycles of a run that the backend kept, for the agent tool `look`; `rtl` has one |

`perf/backends/NAME/planted/`: ordinary programs with one known main cause each, and `cases.json`:

    [{"file": "sum.c", "function": "sum", "cause": "dependency", "fixed": "sum_fixed.c", "held_out": false}]

`cause` is `compute` for a healthy program. Write the held-out ones before you tune, and don't look at their results while tuning.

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

## Rules

- Say where every number comes from. A model or a simulator is never a measurement.
- If running costs money, put it in `Ready.cost`. The tool then refuses to run until a person has agreed.
- Use a shared cause name with your hardware's own word in `detail`.
- Keep saved tool output in `NAME/tests/`, so the tests run on a computer without the hardware.
- Put nothing about your hardware outside your folder. If you need to, the shared part is wrong: fix that instead.
