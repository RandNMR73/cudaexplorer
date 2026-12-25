# Gates

Yosys turns a design into the cells of a chip process. This stage counts them, adds up their area, and follows each one back to the line that caused it.

    python3 explorer.py chip gates FOLDER                         sky130hd, or the process in chip.json
    python3 explorer.py chip gates FOLDER process=asap7 top=grid  another process, or one block
    python3 explorer.py chip gates FOLDER top='grid (GRID=2)'     a block with other parameters. The stages after it go on from that one
    python3 explorer.py chip gates FOLDER against=DEPTH=4         beside the same design with another parameter
    python3 explorer.py chip gates FOLDER against=/whole/path     beside another version of it
    python3 explorer.py chip gates FOLDER prove=true              also prove that the gates do what the source says
    python3 explorer.py chip gates FOLDER --json                  all of it as data, for an agent

Each run is also compared with the one before it, if that had the same block, process and options. So the loop is: change a line, run, read what it cost in area and time, at which lines.

It needs Yosys (tried with 0.72) and a process's cell files: the `sky130hd` or `asap7` folder of OpenROAD-flow-scripts, in `processes` of the explorer's own folder, or where `CHIP_PROCESSES` says.
Verilator is used only for SystemVerilog that Yosys can't read.

## What the numbers are

| Number | Where it comes from | What it leaves out |
|---|---|---|
| Cells, bits in registers | counted in Yosys's netlist | cells that a layout adds: the clock's tree, buffers, fillers |
| Area | the sum of each cell's area in the library | wires, and the empty space between cells |
| Slowest path | ABC's times, from the library's delay tables at one corner | all wires, the registers' own delay, how early their input must be steady |

All are estimates for a named process, tool and corner. asap7 is a process for teaching that no factory makes: use it to compare versions. Its made-up (`FAKE`) cell files aren't used.

A clock's limit, slack and other corners are the Timing stage's. This one only says which logic is deepest, before anything is placed.

Beside OpenSTA, on the same 17 cells of an 8x8 multiply-add in sky130hd without wires, ABC's time was 7% longer (3,193 ps against 2,971), and 2% longer than OpenSTA's own slowest path. 11 cells agreed
within 0.5 ps. The rest is mostly XOR cells: ABC takes the slower of rising and falling for each, where OpenSTA follows one edge through.

ABC also prints a slowest path of its own. It isn't shown: at some cells it goes on to an input that is ready long before the cell's output, which can't be the one it waits for. The path here follows
the latest input of each cell instead. Another path can be just as slow.

## From a cell to its line

Yosys notes the source line of what it makes, but ABC, which picks the final cells, drops that. So it is found again (`trace.py`): the netlist from just before ABC still has the lines, and a cell in the
finished one is matched to the logic between the same registers and signals that computes the same thing.

- A cell with one line is counted there. Registers go to the line that gives them their value, also where
  the cell only gives the opposite of its bit, as all of asap7's do, and ABC has taken the inverter behind it into other logic. A memory's cells go to its declaration.
- A cell that several lines share, or whose line is lost, is under "No single line". It is never divided among lines. "And shared with other lines, up to" says how much of that a line has a part in; those don't add up.

## Memories

A memory of over 2,048 bits stays whole and gets no area. As registers it would dwarf the rest: 16 KB in sky130hd is over 2.6 mm². The stage says so at its line, with what keeps a real memory block (an SRAM)
from taking its place: words needed in the same cycle as the address, or several reads and writes at once. `memories=registers` builds it anyway, up to 131,072 bits in all.

If you know the size of the block you would use, give it, with its source. It is then shown apart from the cells:

    "stages": {"gates": {"macros": {"pad": {"area_um2": 41000, "from": "the maker's data sheet"}}}}

## What it points at

Latches, signals with two drivers, logic that depends on itself, signals nothing drives, values given for switching on (a chip has none), registers nothing needs, lines that left no cell, and cells the process
doesn't have. Two drivers, a circle and a missing cell make the stage fail.

## prove

Yosys's solver compares each block's gates with the block as it was read. Registers and ports are matched by name; blocks inside it and memories left whole are taken out of both sides, and their pins
compared. "Proven" means: from any state in which both agree, they go on agreeing. It trusts the library's description of each cell, and Yosys's or Verilator's reading of the source. A block that isn't
settled in five minutes is said to be open, not wrong. Multipliers often aren't: in the accelerator that comes with the explorer, at 2x2, the block that controls it is proven and the grid isn't.

An address past the end of a memory is left out, and the result says so: the source writes nothing there, while the gates go round to the memory's start.

## The drawing

A block opens as its parts, largest first, or as all its cells if there are 70 or fewer. A part opens as its cells, or as its signals when it has too many. A signal opens as the 40 nearest cells behind it, and
each blue name goes on from there. Clocks aren't drawn.

## For a power estimate later

Nothing here says anything about power. What an estimate needs is kept: `cells.json` has each cell's leakage, if the library gives one number for it, and the load of its pins; `blockN.json` has each cell's kind and
line, and the source's name for each net, under the net numbers of `gates.json`. That is what joins a simulation's changes to cells. The energy of each change is in the library's tables. Until a
layout exists, what the wires add is a guess, and a number that uses one has to say so.

## The files

`reader.py` turns Verilator's tree into plain Verilog, `cells.py` reads the library, `flow.py` runs Yosys, `trace.py` finds the lines, `depth.py` asks ABC for times, `prove.py` proves, `version.py` counts,
`findings.py` and `compare.py` put it in words, `drawing.py` and `view.js` draw.

    python3 chip/stages/gates/tests/test_gates.py        what is checked, and against what, is in its first lines
    python3 chip/stages/gates/tests/test_page.py         the drawing, in a browser of its own
