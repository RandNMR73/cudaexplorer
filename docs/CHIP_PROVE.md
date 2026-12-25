# Prove: does it hold in every run?

A testbench tries some runs. Prove asks a solver about all of them: every input, in every cycle. It checks the asserts, assumes and covers in a design, rules
that you pick instead of write, and whether two versions of a block are the same. It runs on this computer with Yosys, SBY and Z3.

    python3 explorer.py chip prove FOLDER                                        the design's own properties
    python3 explorer.py chip prove FOLDER "rules=onehot(grant); range(count, 0, 8)"
    python3 explorer.py chip prove FOLDER against=faster.sv                      the same outputs?
    python3 explorer.py chip prove FOLDER --json                                 everything, for a program

On the page it is the stage Prove. There you pick a rule and its signals, and a run that fails opens in the RTL views at the cycle that fails.

## What each answer means

| Answer | Meaning |
| --- | --- |
| Proven | It holds in every run of any length. The first cycles were looked at one by one, and the rest follows by induction |
| No failure so far | It didn't fail in the first N cycles. **This isn't a proof**: it could fail in the next one. The stage doesn't pass |
| Fails | A run breaks it. The one shown is the shortest there is |
| Reached, not reached so far, can never happen | The same three for a cover |
| Couldn't tell | Time ran out, the solver gave up, or it couldn't be read. The reason is given |

Cycle 0 is in reset, and nothing is judged in it. After that the reset is an input like the others and may come again at any time.

**Assumptions.** A proof only covers runs that keep the assumptions. The table *What was assumed* says which proofs need which. If the assumptions contradict each
other no run is left, and everything would pass: the stage looks for that, names the ones that clash, and proves nothing. It looks as many cycles ahead as `cycles`
says; a contradiction that only comes later isn't noticed. When the condition of an assert never comes up, that is said too, and the stage doesn't pass.

**When a proof gets stuck.** Induction begins in any state that obeys the rules, also in one the design can never be in. The stage shows the state it got stuck
in and says what kind of rule would exclude it. It first tries some itself: ranges, one-hot, registers that are equal or are the difference of two others. One that
helps is proven too, and is named beside the answer. More `induction` cycles can also help.

## Rules you don't have to write

| Rule | What is checked |
| --- | --- |
| `fifo(PUSH, POP, DEPTH)`, or with `COUNT` last | takes no word when full, gives none when empty; its count is right |
| `order(PUSH, IN_DATA, POP, OUT_DATA, DEPTH)` | words come out in the order they went in, unchanged |
| `handshake(VALID, READY, DATA…)` | valid stays up until ready, and the data doesn't change while it waits |
| `onehot(SIGNAL)`, `onehot0(SIGNAL)` | exactly one bit is set; at most one |
| `range(SIGNAL, LOW, HIGH)` | it stays in the range |
| `written(MEMORY, WHEN)` | no word is read before it was written |
| `always(EXPRESSION)` | the expression is true in every cycle after the reset |

`order` and `written` find what is wrong, but on a right design they often end at *no failure in N cycles*: a proof needs to know what the memory holds, and the
stage doesn't guess rules about that.

Put `assume` in front to promise it about the inputs instead: `assume handshake(in_valid, in_ready, in_data)`. 

### What it suggests

The stage suggests rules that fit the design's signals. It suggests a range only for a counter that the design keeps down itself: one that is only set to numbers and
stepped, and whose next value depends on a comparison with the limit. A register that is loaded from an input, or from another signal, gets none. Each suggestion is
first tried for 20 cycles, for at most 8 seconds in all, and one that a run breaks isn't offered. It is listed apart with what breaks it, because it can still be a real
fault: a counter that is compared with `<= 4` and gets to 5, or a FIFO that takes a word too many.

A suggestion has `guess` before it: `guess range(count, 0, 8)`. When it breaks, that is told as a guess that was wrong, not as an error, and the stage neither passes nor
fails on it. Leave out `guess`, or press *I meant this*, and it counts like your own. When nothing fits, the stage says so and shows how to write an assert.

## Two versions of a block

`against=FILE`, `against=FOLDER` or either with `#MODULE`; `block=NAME` when it isn't the top. Both get the same inputs, and every output must be equal in every
cycle: a version that is a cycle later is different. The answer is *the same* (a proof), *not the same* with the shortest run in which they differ, or *no difference
within N cycles*, which isn't a proof. Registers with no starting value begin the same in both where they have the same name. Keep the names of registers and
signals that didn't change: the proof uses them. Asserts and assumes inside the two versions are left out; give `rules=assume always(…)` for inputs that never come.

## chip.json

```json
"stages": {"prove": {"rules": ["onehot(grant)"], "cycles": 40, "reset_cycles": 2}}
```

`cycles` (20), `seconds` for all of it (120), `induction` (8), `reset_cycles` (1), `rules`, `against`, `block`, `reader`. What is asked for in a run comes before these;
rules are added to them.

## Which assertions are read

Yosys by itself reads no property with a clock. This stage rewrites the common ones, each on its own line, before Yosys sees them:

- `assert`, `assume` and `cover property`, with a clock, `disable iff` and an action block, and their defaults; immediate ones, also `#0` and `final`
- `|->`, `|=>`, `##N`, `not`, `->`, and `$past`, `$rose`, `$fell`, `$stable`, `$onehot`, `$onehot0`
- a named property or sequence without arguments, and a macro that holds one of these

These aren't: `##[a:b]`, `[*n]`, `[->n]`, `[=n]`, `s_eventually`, `until`, `throughout`, `within`, `intersect`, `inside`, `$isunknown`, and a property with arguments. Each is
listed as *Not checked*, with its line and the reason, and the stage then doesn't pass. An assert in a module or an `` `ifdef `` that isn't used is listed as well.

## Designs that Yosys can't read

Yosys's own reader refuses some SystemVerilog, such as `import types::*` in a module's header. Then Verilator reads the design, and Yosys gets what it understood as
plain Verilog, the same way that Gates goes. The result says so, and keeps that Verilog as `plain.v`. `reader=yosys` or `reader=verilator` chooses one.

Gates' way leaves assertions out, as they make no gates. Here each one goes along with a number, and they are counted at the end, so one that got lost is listed as
*Not checked* and the stage doesn't pass. Messages point at the lines you wrote. On this way:

- A loop is written out, so an assertion in it is checked once for each turn: `in_step, turn 4 of 4 in u_many`.
- An assertion inside a function, or in an included file, isn't checked, and is listed. Macros that hold one do work, also when the macro is in an included file.
- An array is one long signal, `out` and not `out[2]`, in rules and in the values shown.
- Interfaces, classes, and names that reach into another module can't be used. When the whole design can't be read, the stage looks for a block of it that can, and offers that.

## What it doesn't show

- Nothing about what no property asks.
- One clock and one edge. A block with two clocks is refused.
- No X: each bit is 0 or 1. A register without a starting value may begin as either.
- Asynchronous resets act at the clock edge.
- Not that something happens at last, only that nothing wrong happens.
- Big multipliers and memories can take more time than there is. Prove the blocks around them, with smaller parameters.
- It is the design as its reader understood it (Yosys, or Verilator where Yosys can't), before gates and layout.

## How it is checked

`python3 chip/stages/prove/tests/test_prove.py` (a few minutes) has designs with a planted bug and their right versions, every form above, and small random
machines whose every state is found by trying. It also ends runs halfway and looks that no solver is left.
