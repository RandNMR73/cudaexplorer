# Power

What a simulated run costs, and which lines, blocks, kinds of cell and moments it goes to. The changes are those of the run, not a rule of thumb, and OpenSTA prices each from the process's own tables.

    python3 explorer.py chip power FOLDER                     the last run of Simulate, or the design's program
    python3 explorer.py chip power FOLDER first=100 last=900  only those cycles
    python3 explorer.py chip power FOLDER period_ns=4         at another clock
    python3 explorer.py chip power FOLDER assume=0.1          without a run: each input changes 0.1 times a cycle, and the rest is guessed. The result says so
    python3 explorer.py chip power FOLDER --json              all of it as data, for an agent

It needs Gates, and a run from Simulate. With a layout it uses the routed wires and counts the clock's tree.

## What to change first

- "By line" has each line's share, and how much of it is only the clock of its registers.
- "Registers clocked while they keep their value" is what a gated clock could save at most: the clock's power in the cycles in which none of that line's bits changed. The gate itself costs a little, and isn't taken off.
- "By block" adds up each copy of a block, with those inside it.
- Energy for each cycle, not watts, is what to compare between two versions: a slower clock lowers the watts and leaves the work's energy as it was. If one version needs fewer cycles, compare the energy of the run.

## How a simulation becomes the switching of gates

The simulation knows the source's signals, not the gates' wires. But the registers and inputs are the same in both. So:

1. Each register bit and input bit is found in the recording by its name.
2. Every other wire is worked out from those with the cells' own functions, for every cycle.
3. The gates also say what each register must hold next. That is compared with the recording, for each bit and cycle, and the result shows how many differ. In every design tried so far none do; for the whole accelerator Abacus (8x8, 6,117 register bits, one multiplication of 5,168 cycles), that is 0 of 31.6 million. It took 2 minutes there. A register that doesn't
   fit isn't used, and is named. Over one in twenty, and the stage refuses: the run is of another design, or of other parameters.
4. How often each wire changed, and how long it was at 1, goes to OpenSTA in a SAIF file.

The result shows how many register bits, inputs and wires were found. What stays unknown, OpenSTA guesses from its neighbours, and the result says for how many.

## The kinds

| | |
| --- | --- |
| Clock | what registers use at each edge even if their value stays, and after a layout the tree that brings the clock to them |
| Registers | a register's value changing, and its input |
| Memories built from registers | the same, for arrays in the source |
| Logic | everything between registers, and what the layout added |
| Leakage | what cells use when nothing changes |

A wire's energy belongs to the cell that drives it. What the surroundings spend on driving the inputs, the clock's own port among them, is not in it.

## What isn't in the numbers

- **Glitches.** Each wire changes at most once a cycle here. In a chip, a wire whose inputs arrive at different times changes more often, above all in multipliers. So the logic's power is too low, and nothing here says by how much.
- **The clock's tree, before a layout.** Its result says what the registers' clock pins need from it at least.
- **Memories left whole.** There is no model for them, so their energy is "not known", never zero, and the result counts how often each was read and written. With the block's data sheet, chip.json can price them. They are then shown apart:

      "stages": {"power": {"macros": {"pad": {"read_pJ": 11, "write_pJ": 13, "leakage_uW": 4, "from": "the maker's data sheet"}}}}

- **Other corners.** Only the typical one is installed. A hot chip leaks far more, and power grows with the square of the voltage.

Nothing here is measured. The run's energy is kept in the shape all profiles here share ([perf/FORMAT.md](../perf/FORMAT.md)), as `modelled`.

## How far to trust it

`tests/test_power.py` has two registers whose changes can be counted on one's fingers, priced from the library's tables without OpenSTA. The numbers were written down before the first run, and it is within 2%:

| pJ a cycle | By hand |
| --- | --- |
| Idle: two clock pins | 0.0814 |
| Busy: and each register's value changing in every cycle, with its wire | 0.1495 |

It also has two copies of a block, one busy and one idle; the sum of all moments against the whole; and a design without a run, which must say that its switching is assumed.

## The files

`activity.py` works out every wire's history, `energy.py` asks OpenSTA, `stage.py` puts it in words and `view.js` draws. `power.json`, which the result names, has every cell's power.

    python3 chip/stages/power/tests/test_power.py
