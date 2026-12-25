# Raspberry Pi and microcontrollers

Take any function in C or C++, choose a board, and see its assembly, what its loop should cost, how much of the chip it takes, and what it does
in QEMU. You don't need the board. To learn why code is slow on one you have, record it there and ask `why`.

    python3 explorer.py open embedded                                          # the page, /embedded/
    python3 explorer.py embedded embedded/examples/divide.c --board pico       # the same as text; --json for an agent
    python3 explorer.py embedded src/filter.c:rms --board pi5                  # one function of a file of yours
    python3 explorer.py embedded embedded/examples/divide.c --all              # every board, side by side
    python3 explorer.py embedded boards pico                                   # the facts about one board, with sources
    python3 explorer.py embedded memory pi5                                    # its caches, memories and address tables
    python3 explorer.py embedded core pico2                                    # inside its core, from fetch to finish
    python3 explorer.py embedded pair pi3 'ldr x0, [x1]' 'add x2, x0, x3'      # can these two start in the same cycle, and why not
    python3 explorer.py lower embedded/examples/divide.c --on embedded --target pico    # every form the compiler makes
    python3 explorer.py perf why run.boardlog                                  # explain a recording from a real board

It needs Homebrew's LLVM (`brew install llvm`). Running also needs QEMU (`brew install qemu`) and a linker that writes ELF: `ld.lld`, or the
`rust-lld` that comes with Rust. Without them, the listing, timing and compiler steps still work.

## Any function

Name it as `FILE:FUNCTION`, or leave the name out when the file has one, or one that the others don't call. It may take numbers, pointers, structs, lists and text, and return anything.
What the file doesn't give is made up, and the first line says so:

    rms, line 12. Made up: len = 256, x[256]. 1 KB of data.

A line such as `//@ len = 64` or `//@ x = len + 16` in the file sets one yourself. A buffer's length comes from running the function once on this Mac with every load and store watched.
Code that only the chip can run, such as a write to a pin's register, can't be watched: its lengths are a guess, and its results aren't compared. [calls/README.md](../calls/README.md) has the rules and
what can't be called: a function that is given another function, a member of a class, a template nothing uses. A function without a loop is timed as a whole.

## The boards

| Board | Core | Time of a loop | QEMU machine |
| --- | --- | --- | --- |
| `pi-zero-2w`, `pi3` | Cortex-A53 | modelled, own table | `raspi3b` |
| `pi4` | Cortex-A72 | modelled with the Cortex-A57's table | `raspi4b` |
| `pi5` | Cortex-A76 | modelled with the Neoverse N1's table | `virt` with this core: not a Pi |
| `pico` | Cortex-M0+ | documented: Arm's manual | `microbit`, a Cortex-M0 |
| `pico2` | Cortex-M33 | modelled with the Cortex-M4's table | `mps2-an505`, another board with this core |
| `pico2-riscv` | Hazard3 | documented: the core's own document | `virt`, a plain RISC-V machine |
| `stm32f407` | Cortex-M4 | modelled, own table | `netduinoplus2`, an STM32F405 |
| `teensy41` | Cortex-M7 | modelled, own table | `mps2-an500`, another board with this core |

[ADDING_A_BOARD.md](../embedded/ADDING_A_BOARD.md) adds one with a single file and no code.

## What each number is

- **Cycles an element** come first, since the compiler unrolls and vectorizes differently for each core. An element is one pass of the innermost
  loop in your source. How many of them one pass of the machine code does is LLVM's own count, from its line table. "At least" means that something isn't in the time.
- **Modelled**: llvm-mca's estimate, from LLVM's table for the core. Nothing ran. Where LLVM borrows another core's table, it says so. Where a
  table is known to be too low, the time shown first is put right with the maker's number: LLVM 23 lets a Cortex-M4 divide start every cycle,
  and Arm's manual says 2 to 12 cycles. Without such a number, it would say "at least".
- **Documented**: cycles added up from the maker's manual, for cores that LLVM has no table for. A range means that a branch may or may not be
  taken. Time inside a called routine isn't included, so the time is "at least", the calls are counted, and a short run in QEMU shows what share of the instructions is theirs.
- **Flash**: the reads a loop needs, times what the maker says one wait costs. It is a range from nothing to the most, since whether the
  chip's cache or fetch-ahead hides a wait can't be known without the chip. For a Pico's flash the cost is a lower bound worked out from the start-up code's clock settings.
- **Simulated**: run in QEMU without an operating system. It shows that the results match the same code on this Mac, how many instructions
  ran on each line, and how deep the stack went. **It never gives a time**: QEMU models no pipeline, cache or flash.

A software routine's instructions (floating point on a Pico, say) are counted apart. They are this explorer's own small library,
[soft.c](../embedded/runtime/soft.c), so on a real board the count differs: a Pico's SDK uses faster ones in its boot ROM.

QEMU is lenient about some things. A Pico's core traps on unaligned addresses, and QEMU's does too; caches, bus contention and flash don't exist there.

## Memory levels, and inside the core

The Memory tab draws each way into memory: the caches and address tables of a Pi, the flash cache of a Pico, tightly coupled memory, the STM32's flash accelerator. It says so where there is no cache.
Inside the core shows each part from fetch to finish: how many instructions go at once, which pairs can, each unit, what makes one wait, and what a branch costs. Choose a part for its numbers,
each with its source and, where sources disagree, the others' numbers too. **What nobody has published says "Not known".** Some of it was measured by people outside the makers, on another board with the same core; the note then says which. A number from a forum or the press has "weak source" beside it.

Below the parts you can ask about two instructions: whether they can start in the same cycle, and what stops them: a result that isn't ready, the one unit both need, or a rule of the core. A grid shows every kind of work
after every other. "Not known for sure" means that no source says, that the sources disagree, or that it depends on something the text of an instruction doesn't show. On the Pi 4 and Pi 5, instructions start in any order, so there are no such
rules. A table lists the results that reach some instructions sooner or later than others. It is all what the sources say about one pair, not a time.

### How far the in-order model can be trusted

`core/model.py` can follow a loop through the A53, M33 and M7. It has not been compared with a board of ours, so no page or command shows its time for your code. It was compared with timings that others published
together with the code they timed. Each prediction was committed before the published number was read:

    python3 explorer.py embedded published

| Source | Compared | The same | Off to the side the prediction allowed for | Wrong |
| --- | --- | --- | --- | --- |
| Quinapalus, Cortex-M7: integer | 34 | 28 | 1 | 5 |
| loads | 12 | 7 | 2 | 3 |
| single precision | 19 | 14 | 2 | 3 |
| double precision | 19 | 4 | 1 | 14 |
| After the corrections below: Arm's forum, Cortex-M7 floats (weak source) | 3 | 3 | 0 | 0 |
| Howe and Westerbaan, Cortex-M7 double adds | 3 | 0 | 0 | 3 |
| ST's forum, Cortex-M7 adds and ors in a loop that isn't shown (weak source) | 2 | 0 | 0 | 2 |
| Daniel Estévez, Cortex-A53: one loop | 1 | 1 | 0 | 0 |

These are the predictions as they were made; a later fix doesn't change them. One loop says little about the A53, and it is partly luck: by the author's count its pair load takes 4 cycles and the wait before the store 2,
and the model has 3 and 3. Nothing with both code and timings was found for the M33.

**The corrections.** From Quinapalus' page the M7 got its own times for 64-bit adds, multiplies, divides and roots, and the rule that an add which takes a result in the same cycle gives its own a cycle later. The page and the command show
what the model says now beside each old prediction: 75 of the 84 rows agree. That is no test, as it was made to agree. The nine others are two big constants side by side, loads that both need the same half of the memory, a multiply-add
after a load that moves its pointer, a load into the register that an add writes, and a 64-bit add beside a load of 64 bits or two registers.

**The test after it** used timings nobody here had read. The float rules held. The double add didn't: Howe and Westerbaan timed ten in a row at 10 cycles when both numbers have the same exponent, 19 when the exponents differ, and 16 on average
with random numbers. **So a double add takes 1 cycle or 2, depending on your data**, and no fixed number is right. The model says 2. No unused timing of chained integer adds was found, so that rule hasn't been
tested. One part of it isn't settled either: whether in a chain of adds the third starts one cycle after the first two, as the model has it, or two. In a long chain both come to one add a cycle.
The model also lacks one thing Arm's forum shows: a float multiply-add slows down the float instructions around it, to 2 or 2.5 cycles each.

Nothing here simulates your program through these parts yet: the time in Cost is LLVM's or the manual's.

## Why is it slow on my board?

**Nothing in this part has run on a real board.** The readers were tested on made-up recordings, each labelled as made up. Take the first answers with care.

On a Raspberry Pi with Linux, copy [pi_record.sh](../embedded/record/pi_record.sh) over and run your program under it:

    ./pi_record.sh -o dot.boardlog ./dot 4096

In a microcontroller's project, add [cycles.h](../embedded/record/cycles.h). Its first lines show the five calls to make. Save what it prints as
`fir.boardlog`, and put the program's `.elf` beside it as `fir.elf` so that samples find their lines.

What a recording can tell depends on the core:

| Core | What it can tell | What stays unexplained |
| --- | --- | --- |
| Cortex-A53 | cycles lost to load misses, earlier results, stores, instruction supply | the rest |
| Cortex-A76 | cycles lost at the front end, and at the back end when loads miss | a full back end without misses |
| Cortex-A72 | useful work only: its counters don't count stalled cycles | nearly everything; it lists suspects |
| Cortex-M0+, M4, M33 | flash waits (needs a copy in RAM), software floating point, divides, 64-bit maths, unaligned data | time in interrupts |
| Cortex-M7 | the same, but not what holds up your own code | that |
| Hazard3 | flash waits only: sampling isn't written for it | the rest |

[planted/](../perf/backends/embedded/planted) holds 12 programs with one known trouble each, for whoever has the boards to grade it with. There is no grade yet.

## Tests

    python3 calls/tests/test_calls.py                            # calling any function
    python3 embedded/tests/test_pairing.py                       # which two instructions start together
    python3 embedded/tests/test_boards.py                        # the Emulator class starts QEMU many times
    python3 embedded/tests/test_page.py                          # the page in a narrow window, in a headless Chrome
    python3 perf/backends/embedded/tests/test_embedded.py        # the readers, on made-up recordings
