# Inside a core

What a processor core is made of, from the front end to retirement, and what one loop of your program does in it.

    python3 explorer.py core                              # this Mac's cores: every part, with its size or width and how that is known
    python3 explorer.py core apple_m3 --part p_rob        # everything known of one part, who says so, and the curve behind it
    python3 explorer.py core FILE[:FUNCTION]              # a loop through it: where every slot went, how full each queue was
    python3 explorer.py core FILE --run                   # with the measured time, and the part of it the model can't explain
    python3 explorer.py core FILE --core e --turns 3      # on an efficiency core, three turns instruction by instruction
    python3 explorer.py core FILE --real                  # with the addresses one call really touches, and the way its branches really go
    python3 explorer.py core FILE --wrong 20              # what if a branch in it is guessed wrong once in 20 turns
    … --json                                              # everything the view knows

On the page it is the tab **Cycle by cycle** (key 7), for a chip whose parts are known one by one. So far that is the Apple M3; for another chip the tab shows llvm-mca's schedule and says so ([CPU_DEEP.md](CPU_DEEP.md)).
`python3 explorer.py cycles` uses the same model and draws the turns as text. Choose a part to see each value anybody has for it, and its curve. Choose an instruction to see its whole life.

![A loop inside an M3's performance core](core-dark.jpg)

What limits only some places of a scheduler, such as how many multiplies it can hold, shows once you choose that scheduler.

A loop with two steady states, and one instruction's life:

![A counter in memory: 1.00 or 4.01 cycles a turn](core-light.jpg)
![Three turns, instruction by instruction](core-life-light.jpg)

## What is measured and what is modelled

| | Kind |
| --- | --- |
| sizes, widths, latencies of the M3's cores | measured on this Mac by timing, without admin rights, unless marked otherwise |
| values for an M1 or an A17 Pro beside them | published by the person named |
| what Apple has published | almost nothing. What nobody has measured says **not known** |
| what your loop does in the core | **modelled**, one cycle at a time. Nothing watched the core cycle by cycle. macOS does give some counts without `sudo`: a thread's exact cycles and instructions, apart for the two kinds of core (that is how every time here is measured), and, with the full Xcode, samples of events such as wrong guesses and cache misses. They say how often something happened in a run, not what each place did in each cycle. Tried from an account that is an administrator; a standard one wasn't |

**Every slot is accounted for.** The narrowest part of a performance core takes 9 instructions a cycle, so a cycle has 9 slots. Each is used, or lost to one cause:

| Cause | |
| --- | --- |
| a queue is full | with the instruction that holds it up, and what that one waits for |
| front end empty | nothing had been fetched, or a jump ended what could be |
| wrong guess | the time to get back to the right path |
| unexplained | with **Measure it too**: the run took longer than the model has a reason for. It is never shared out over the others |

**An efficiency core's times aren't checked.** Its sizes and rates are measured, but macOS runs what `--run` measures on a performance core, so no modelled time of a program there has been compared with a real one. The page and the command say so beside the number.

"Which queue stops the core first" is the first one to be full in the run. The one that costs most can be another, and is the first in the list.

## The Apple M3's two cores

Sizes are how many of one kind fit behind something unfinished. In brackets, what others published for an M1, or for an A17 Pro (same generation) where it says so.

| | Performance core | Efficiency core |
| --- | --- | --- |
| Fetch, instructions a cycle | 16 (16) | 8 (8) |
| Decode, instructions a cycle | 9 (A17 Pro: 9), across at most 2 taken jumps | 5 |
| Taken jumps a cycle | 1, over 4 KB of code; every 2 cycles to about 12 KB, then 3 | 1, over 4 KB; then 3 |
| Return stack | 50 calls (50) | 32 (32) |
| Instruction TLB | 192 pages (192) | about 192 (128) |
| Instruction cache | 192 KB, from macOS | 128 KB, from macOS |
| Random outcomes the predictor learns | about 98,000 by 16 branches, 33,000 by one | about 12,000 by 16 branches, 2,000 by one |
| Jumps it looks back over | 112, not 116 (100) | 56, not 60 (60) |
| A learned branch that lately went the other way | 1 cycle later, for about 10 turns | not worked out |
| From a wrongly guessed branch to the right instructions | 10 cycles, fitted; 15 to 22 lost in all | 12, fitted; 13 to 24 in all |
| Retire queue | 315 groups of up to 7 (A17 Pro: 320) | 107 groups of up to 7 (59, 60) |
| Renames in flight | 654 (623) | 128 (111) |
| Integer registers free | 343 (362) | at least 122 (77) |
| Vector registers free | 386 (382) | at least 123 (74) |
| Flag registers free | 118 (123) | 43 (38) |
| Branches in flight | 135 (144) | 55 |
| Load queue | 144, and 70 more wait in front of it (130) | 36, and 24 more (30) |
| Store queue | 122; 133 fit if only arithmetic follows (60) | 36; 43 if only arithmetic follows (18) |
| Integer scheduler | 189 (A17 Pro: 163 + 24) | 46 (36) |
| Load and store scheduler | 70 (A17 Pro: 60 + 10) | 24 (24) |
| Vector scheduler | 174 (A17 Pro: 160 + 14) | 38 (36) |
| Integer units | 8: 4 set flags, 2 of them branch; 2 multiply, 1 of them does the rest | 4: 3 set flags, 2 branch, 1 multiplies |
| Load and store units | 4: 3 load, 2 store | 2: both load, 1 stores |
| Vector units | 4: 1 divides | 2: 1 divides |
| A compare and its branch | one place at decode if it jumps, else two; one unit | one place at decode |
| Retire | no limit seen, at least 9 | 3.4 to 4.2 groups a cycle (4) |
| Not known | how much is fetched ahead; which unit takes which rarer instruction | the same |

The published numbers are by Dougall Johnson ([M1 performance core](https://dougallj.github.io/applecpu/firestorm.html), [efficiency core](https://dougallj.github.io/applecpu/icestorm.html),
[A17 Pro](https://mastodon.social/@dougall/111107168146061508)) and Jiajie Chen ([M1](https://jia.je/hardware/2024/12/26/apple-m1/)). The load value predictor is from Jason Kim and others
([FLOP](http://yuval.yarom.org/pdfs/KimCGY25.pdf)). Where a value differs, both are kept.

**Where others disagree with these numbers**

- An A17 Pro takes 3 untaken branches a cycle (Dougall Johnson). This M3 took 1.99, however far they would have jumped.
- An A17 Pro takes 6 `adr` a cycle (the same). This M3 took 2.56, less than its adds.

**Three values two of this project's own tools disagreed on**, and what new loops showed. In all three the chip page holds up, so nothing there was changed.

| | Here, before | Chip page | Now |
| --- | --- | --- | --- |
| Multiply-and-adds a cycle | 3.24 | 4.0 | **4.0**. With 16 sums side by side it is 3.98, with 28 it falls to 3.5: the order of the work gets in the way, not the units (`show fmla_rate`) |
| Loads in flight | 213 | 142 | **Both right, of different things.** The queue holds 144. Behind it 70 more loads wait in the load and store scheduler, and arithmetic still gets past those; another load doesn't always (`show loads_then_load`). The efficiency core adds up the same way: 36 and 24 are the 59 it had |
| A wrong guess, cycles in all | 14.1 | 15.7 | **15.7 holds**. The loop here was at fault: the core learned part of its 524,288 random outcomes. With a random number that never repeats it is 14.8 with nothing but a shift before the branch, 15.9 with two more instructions, 21.7 with eight (`show guess_late`). The model counts from where the branch is worked out, and there 10 fits all eight loops within 0.7 cycles a turn (`core/guess_fit.py`) |

### How a size is found

One long chain A of square roots, N instructions of one kind, then a second chain B that needs nothing from A. While the N fit into the core behind the unfinished A, B runs beside A
and the two take the time of one. Where B has to wait, something is full. Henry Wong described the method in 2013, and both people above used it on Apple's cores.

    python3 core/measure.py list            # every experiment, and what it found
    python3 core/measure.py show adds       # its curve
    python3 core/measure.py run --again     # all of them again, about 40 seconds
    python3 core/measure.py write           # into core/chips/apple_m3.json

A size read like this is a limit on one kind of instruction. What the queue is called inside, only Apple knows. And if nine instructions enter together or not at all, as the next
section suggests, a queue may be up to eight places bigger than its curve shows.

## A stored value read back

A load of what a store has just written has no single cost on an M3: 1 to 7 cycles from store to store, for one and the same `ldr`, `add`, `str`. This is what decides it.

**On a performance core it costs nothing if the load is renamed in a later cycle than the store, and about 6 cycles more if both are renamed in the same one.**

A cycle's group is 9 instructions, and it runs on across jumps. A compare and the branch after it count as one of them if the branch jumps. So a load D instructions after its store shares its cycle in 9 − D of 9 turns, and not at all from 9 on:

D and the loop count places, not instructions:

| D | Loop | Rule | Measured |
| --- | --- | --- | --- |
| 1 | 11 | 6.33 | 6.35 |
| 4 | 13 | 4.33 | 4.35 |
| 7 | 14 | 2.33 | 2.34 |
| 9 or more | 16 | 1.78, the width alone | 1.78 |

The rule was written down first and then tried on 74 new loops: 72 came within 0.15 cycles. The model, which has the rule but none of these numbers, gives the same 72 within 0.35. It only does so if
a group of nine enters whole or not at all: when a full window may split a group, the model has the pair in different cycles far too often.

| | |
| --- | --- |
| quick | 4, 8 or 16 bytes, integer or vector, always at the same place: also over a 64-byte line, with an index, by another base register, on the stack |
| never quick | 1 byte; a pair (`ldp` after `stp`); another size than was stored; **a place that moves each turn**, as in `a[i] = a[i-1] + …` |
| two answers | a loop shorter than 9. If each turn enters in a cycle of its own it is quick and stays so; once it has fallen behind, groups of nine cut across the turns and it is slow. **Both times are shown** |
| not explained | the two of 74: one that took 27, and one of 17 instructions that took 3.99 instead of 1.89 |

**The two steady states can be chosen.** The same loop, started on an empty core and started behind a long chain that lets the core fill up (`show hand_short`), cycles a turn:

| Places in the loop | 4 | 5 | 6 | 7 | 8 | 9 | 10 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| started clean, measured | 1.02 | 1.02 | 1.02 | 1.02 | 1.02 | 1.02 | 1.68 |
| modelled | 1.00 | 1.00 | 1.00 | 1.00 | 1.00 | 1.00 | 1.66 |
| started behind, measured three times | 3.7 to 4.1 | 3.09 | 2.9 to 3.1 | 3.7 to 3.8 | 3.09 | **4.0 to 6.2** | 1.77 |
| modelled | 4.01 | 3.01 | 3.01 | 3.41 | 3.00 | **1.00** | 1.66 |

The start itself is about 0.08 of each measured number, and the Mac was busy in all three runs. For the loops of 4 and 5 the model needs one more rule: a group of nine runs across at most two taken jumps. It was read off these two loops, so only the
others test it. The loop of 9 is not right: it always falls into groups the same way, and which way isn't predicted.

So a counter or a running sum in memory is as good as in a register, once 9 instructions lie between its store and its next load. A sum along an array never is: keep it in a register.

An efficiency core doesn't do this: 5.2 to 5.4 cycles, at every distance. Now and then a whole run of it takes 36 to 52 cycles a turn, and why isn't known.

## How far to trust the model

**Against hardware whose inside can be read.** The tiny accelerator of [PERF_RTL.md](PERF_RTL.md) is simulated from its Verilog, so its queue can be watched. For five programs, the model gives the same time, the
same number of instructions in the queue in every one of the cycles compared, and the same reasons to wait. It starts instructions in order, so this says nothing about the parts that are out of order.

    python3 core/tests/tiny/truth.py --kept

**Against loops worked out by hand.** `core/tests/planted/queues.c` has two loops for each queue that a loop can fill: one that fits and one that doesn't. By hand, the first takes one chain's time
and the second nearly that of two.

| Queue | Fits, by hand | modelled | measured | Too many, by hand | modelled | measured |
| --- | --- | --- | --- | --- | --- | --- |
| Integer registers | 312 | 330 | 339 | 624 | 633 | 651 |
| Flag registers | 312 | 319 | 333 | 624 | 633 | 651 |
| Branches in flight | 312 | 318 | 341 | 624 | 631 | 651 |
| Retire queue | 312 | 328 | 343 | 624 | 634 | 644 |
| Renames in flight | 312 | 334 | 343 | 624 | 632 | 643 |
| Integer scheduler | 312 | 324 | 334 | 624 | 638 | 644 |
| Of those, multiplies | 312 | 326 | 329 | 624 | 642 | 652 |
| Load and store scheduler | 312 | 322 | 325 | 624 | 645 | 653 |
| Vector registers | 182 | 195 | 228 | 364 | 371 | 393 |
| Vector scheduler | 182 | 200 | 215 | 364 | 380 | 389 |

In each loop on the right the model loses most places to the queue it was made for. The measured times are 1 to 8% above the model, but for the vector registers that fit: 17%. **That one isn't explained**, so take a loop that nearly fills the vector registers with care.
No loop fills the load or the store queue in the model, because a load there is over as soon as its data is there, and the scheduler fills first.

**Against ordinary loops.** Whole calls on this M3:

| Loop | Modelled, cycles a turn | Measured | |
| --- | --- | --- | --- |
| `dot.c` | 42.55 | 42.94 | the running sum, and a full vector scheduler |
| `saxpy.c` | 3.20 | 3.13 | the simpler model, `cycles --cpu measured-costs`, says 2.67: it has no schedulers |
| `int8_dot.c` | 3.00 | 2.83 | the model is too slow. It gives `sdot` 3 cycles from one sum to the next; an add of the same kind was measured at 2.66 |
| `gemm.c` | 3.20 | 4.31 | short inner loops, so much of a call is outside them |
| `deep/chain.c` | 16.04 | 15.87 |  |
| `deep/divider.c` | 8.00 | 8.02 |  |
| `deep/front.c` | 4.00 | 4.09 | 37 instructions, the last two as one |
| `deep/prefix.c` | 7.02 | 6.96 | a sum along an array |
| `deep/random.c` | 3.01 | 3.01 |  |
| `deep/forward.c` | 1.00 or 4.01 | 3.95 | a counter in memory, in a loop of 5 |
| `planted/handover.c:near` | 1.00 or 4.01 | 1.02 | the same, and here the quick one |
| `planted/handover.c:far` | 1.33 | 1.34 | 13 instructions, the last two as one |
| `deep/collide.c` | 1.00 | 1.87 | loads that push each other out of the cache; 3.16 in another run. With `--real` 1.26, since only the reuse is modelled and not the sets |
| `deep/twice.c` | 1.00 | 2.20 | half of its loads miss the first cache |

**Against loops with branches that go both ways.** `core/tests/branchy/run.py show` compares them, with the branches of one call recorded. A call has 4,096 turns, whose outcomes the core can remember from one call to the next, or 200,000, which it can't. In cycles a turn:

| Loop | | Model, 4,096 | Measured | Off | Model, 200,000 | Measured | Off |
| --- | --- | --- | --- | --- | --- | --- | --- |
| `above` | half of its turns add | 2.00 | 2.86 | −30% (−65%) | 9.23 | 9.82 | −6% (−11%) |
| `rare` | one turn in 64 does more | 1.37 | 1.53 | −10% (−19%) | 1.39 | 1.48 | −6% (−15%) |
| `ladder` | five ways, by up to four branches | 3.94 | 4.47 | −12% (−54%) | 14.29 | 12.15 | +18% (+11%) |
| `pack` | stores in half of its turns | 2.00 | 2.87 | −30% (−65%) | 9.25 | 9.77 | −5% (−10%) |
| `bits` | a loop of up to 6 turns in the loop | 5.97 | 6.47 | −8% (−54%) | 19.25 | 19.12 | +1% (−5%) |
| `gcds` | divisions, until one leaves nothing | 7.13 | 7.42 | −4% (−4%) | 43.20 | 46.19 | −6% (−9%) |
| `words` | two branches that know of each other | 2.53 | 1.69 | +49% (+1%) | 4.43 | 3.27 | +36% (+15%) |
| `steps` | a chain in one way and none in the other | 2.02 | 2.67 | −24% (−24%) | 9.49 | 11.79 | −20% (−24%) |
| `clip` | three ways | 1.98 | 2.16 | −8% | 7.06 | 6.54 | +8% |
| `zeros` | a branch behind a branch | 1.95 | 1.91 | +2% | 6.84 | 6.55 | +4% |
| `every` | the other way every 8 turns, nothing random | 1.99 | 2.01 | −1% | 2.09 | 2.00 | +4% |
| `digits` | a loop of 1 to 3 turns in the loop | 6.26 | 5.06 | +24% | 9.03 | 8.46 | +7% |

In brackets: the first model's, committed before any of them was timed. It took a branch that is guessed right as free, and was up to 65% too quick where the outcomes are learned.
An experiment of its own (`core/measure.py show turning`) showed why: a branch that has lately gone the other way is followed a cycle later, for about ten turns, though it is guessed right. With that rule, which comes from the experiment and not from these loops, half of the first 16 are within 11% instead of 15%.
The last four loops were written after that and predicted before they were timed. Seven of those eight times are within 9%.
**`words` isn't explained**: the real core is a third quicker than the rule says. Which branches are guessed wrong is modelled throughout, never recorded.

What it leaves out:

- Every load hits the first cache and every branch is guessed right, unless you ask for **Real places and branches** or **Wrong guess**. A load that steps evenly is taken as fetched ahead.
- Every branch inside the loop is taken as not jumping, unless you ask for **Real places and branches**. Then one call is recorded and each turn runs what it really ran. Which of those branches the core guesses wrong isn't recorded; that is modelled (`cpu/paths.py`).
- A learned branch that changes its way every 4 to 6 turns costs up to half a cycle a turn more than the model says, and one with a long pattern up to 0.8.
- The load and store queues are only filled by loads that miss, so without real places they never stop the model.
- On an efficiency core, a wrong guess behind 16 or more dependent instructions costs 1 to 2 cycles a turn more than the model says.
- The load value predictor, wrong guesses about whether a load may pass a store, and everything outside the loop.
- The oldest instruction that is ready goes first, to the unit that can do the least else. How the real core chooses isn't known.
- A short call can be quicker than the model. Its time is for a loop that goes on. A sum over structs that takes 16 turns a call was modelled at 42.5 cycles a turn and measured at 35.5 to 38.8; with 65,536 elements it measured 45.3, on a busy Mac. Under 64 turns a call, the view says this.
- Calls overlap too: the next can start while the last is still being worked out. Summing floats in order needs 2.66 cycles an element by the model. Calls of 256 took 1.5 to 2.2, and calls of 16,384 took 2.70 and 2.72. The view says so when the gap is no more than the core can hold at once.
- How long a floating-point compare takes to set the flags wasn't measured. The model uses one cycle, which is too short.

## Another chip

Write `core/chips/ID.json` as [core/FORMAT.md](../core/FORMAT.md) says and run `python3 core/check.py ID`. The command and the page show it, for a GPU or a Tensix core too. A program can be followed
through it once `work` says what each class of ARM instruction costs and the file says `"programs": "arm64"`: do that when you have compared the model with the chip.

## Files

| File | What it does |
| --- | --- |
| `core/FORMAT.md`, `core/check.py`, `core/chips.py` | the format, its checker, and what reads it |
| `core/chips/apple_m3.json` | the M3, written by `core/measure.py write` from `core/mac_parts.py` and the measurements |
| `core/measure.py`, `core/probe.c` | the experiments |
| `core/model.py` | a loop through any such core, cycle by cycle |
| `cpu/pipe.py`, `cpu/pipecli.py`, `cpu/web/pipe.js` | ARM instructions as classes of work, the command, and the tab |
| `core/tests/`, `explorer_tests/test_core.py` | `python3 -m unittest explorer_tests/test_core.py`, about a minute; `core/tests/test_model.py` and `test_check.py`, a second, each on its own |
