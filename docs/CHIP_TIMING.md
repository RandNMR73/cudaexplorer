# Timing

How fast the clock can go, and which line of the design stops it from going faster. OpenSTA, inside OpenROAD, adds up the delays along every path from the process's own tables.

    python3 explorer.py chip timing FOLDER                    the fastest clock and what limits it
    python3 explorer.py chip timing FOLDER period_ns=4        hold it against a clock of 4 ns
    python3 explorer.py chip timing FOLDER wires=routed       with the wires of a layout, which is made now if there is none
    python3 explorer.py chip timing FOLDER --json             all of it as data, for an agent

It needs Gates to have run. It works before a layout, and better after one.

## What to change first

"Lines where paths end" lists each line whose registers are reached late, slowest first, with the period each needs. The clock can't go faster than the first row, so that is the line to change, or the one its
path begins at. "Where the slowest path's time goes" splits that one path by line. The drawing shows it step by step: each cell, the wire before it, and the line it came from.

After a change, run Gates and Timing again. When the first row moves, another line limits the design.

## Where the wires come from

Each result says which it is:

| | |
| --- | --- |
| guessed | There is no layout. Each wire is as long as the library's table says for its number of loads (23 µm for one in sky130hd), with the resistance and capacitance of the metal layer met2 in OpenROAD's file for the process |
| none | There is no layout and the library has no table (asap7). Real times are longer |
| extracted | From the routed layout: OpenROAD worked out each wire's resistance and capacitance from its shape |

How good the guess is, on the FIFO that comes with the explorer:

| | Guessed | Extracted |
| --- | --- | --- |
| Shortest period | 2.62 ns | 2.31 ns |
| The line that limits it | fifo.sv:13 | fifo.sv:30 |

The guess was slower because one gate drives many loads there, and a layout puts buffers at such a place. The result warns of it ("past what the library's tables cover"). So before a layout, trust the
order of lines with ordinary loads more than that of a line with this warning.

Before a layout the clock reaches every register at the same moment, because its tree isn't built. Hold slack and skew mean something only after one.

## When nothing passes

- **No clock.** The answer is "not checked", never a pass, and it says how many registers that leaves out.
- **No period.** The fastest clock is worked out, but nothing passes or fails. `"period_ns": 4` in chip.json gives one.
- **Registers the clock doesn't reach** are listed at their lines, and the whole is "unknown".
- **Memories left whole** have no timing here. Paths into and out of them are not known, the result says so, and it is "unknown" even when all other paths are fine. The real limit may be there.
- **Ports.** Nobody can know from the source when inputs arrive and when outputs are needed. A fifth of the period is assumed for each and shown as a number of its own, so it never fails the design. Give the real ones:

      "stages": {"timing": {"input_delay_ns": 0.5, "output_delay_ns": 0.5}}

A `.sdc` file in the design's folder isn't run: it is a program. So false paths and paths that may take several cycles can't be said yet; each counts as one cycle.

## How far to trust it

This is not sign-off. Only the typical corner (sky130hd: 25 °C, 1.80 V) is installed. A real chip must also meet its clock with slow transistors, heat and low voltage, and hold its values with fast ones,
cold and high voltage. The paths are the design's own, but the number of MHz is for this corner.

Tested against:

| | By hand | OpenSTA here |
| --- | --- | --- |
| Two registers in a row, worked out from the library's tables (`tests/byhand.py`) | 0.4008 ns | 0.4005 ns |
| Of it, clock to output | 0.2836 ns | 0.2836 ns |

OpenSTA's own command for the shortest period isn't used. It leaves out paths that have half a cycle (between the clock's two edges), and a register when the latest of all paths to it begins at a port, which
made one design look 15% faster than it is. Here the period is moved until the worst slack is nothing, with ports kept apart. A test runs at 2% more, which must pass, and at 2% less, which must fail.

Against Gates' own estimate, without wires, on Abacus's slowest multiplier path (29 cells, sky130hd): Gates says 8.02 ns, OpenSTA 7.75 ns on the same cells. Most cells agree to 1 ps. The difference is
in the exclusive-ors, in the first cell, which Gates gives a slower input edge, and in the last, which Gates gives a load. OpenSTA's own slowest path without wires is a twin of it in another multiplier,
7.93 ns. With guessed wires the limit moves to chip.sv:113 (10.76 ns, from edge to edge): there one small gate drives 80 loads and takes 4.57 ns by itself. A layout puts buffers at such a gate, so don't
rewrite that line before a layout says the same.

`tests/test_timing.py` also has a multiplier planted among easy registers, which must be named; a design with no clock; one with a second clock nobody named; and copies of a block inside another.

Gates shows a slowest path of its own, from ABC. It leaves out all wires, the register's own delay and how early its input must be steady, so it is always shorter than the period here. On the same cells it also
reads a little high at XOR gates, where ABC takes the worse of a rising and a falling edge and OpenSTA follows one of them through: 3.19 ns against 2.97 ns on one path of 17 cells. Use Gates to see which logic is
deep, and this stage for how fast it is.

## The time of a run

If Simulate has run, its cycles times the period give the run's time, at the clock asked for and at the fastest. That takes for granted that what surrounds the design, such as main memory, needs as many
cycles at that clock as the testbench gave it.

## The files

`names.py` follows each cell of the netlist back to its line, `netlist.py` reads netlists and what each cell does, `sta.py` gives OpenSTA the clock, the wires and the ports, `run_tcl.py` is what it is asked,
`paths.py` reads its answers, `stage.py` puts them in words and `view.js` draws. `timing.json`, which the result names, has every end with its slack.

    python3 chip/stages/timing/tests/test_timing.py
