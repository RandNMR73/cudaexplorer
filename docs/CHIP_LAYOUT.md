# Layout

OpenROAD places the cells that the Gates stage made and routes the wires between them: a floorplan with a power grid, placement, a clock tree, routing, fillers, and each wire's resistance and
capacitance.

    python3 explorer.py chip layout FOLDER                                     with the clock in chip.json's period_ns
    python3 explorer.py chip layout FOLDER period_ns=4 utilisation=60          another clock, and a tighter floorplan
    python3 explorer.py chip gates FOLDER process=asap7                        the process is chosen there, and Layout goes on from it

**How long.** OpenROAD gets half of the computer's cores. Timed with 4 threads on a Mac with 8 cores, in sky130hd: 890 cells 42 seconds, 3,128 cells 137 seconds, 12,722 cells seven and a half minutes; 41,491 cells
weren't done after ten minutes. So a block of over 5,000 cells isn't started at once: the stage says how large it is and roughly how long it takes, offers a smaller one (one of the design's blocks, or what
chip.json calls `small`), and goes on when asked with `large=true`.

It needs OpenROAD (tried with commit 5081f51) and the process's folder from OpenROAD-flow-scripts, which the Gates stage describes. Scripts of the process are run from there. None is copied here.

## On the page

The drawing shows the layout after each step: the floorplan, after placement, after the clock tree, after routing.

| | |
| --- | --- |
| Blocks, Kinds | each cell in its block's colour (the three largest have one; any other can be chosen), or as register, logic, or added by the layout |
| Wires | each layer on or off, with vias, the power grid and fillers |
| Density | the part of each tile that cells cover, without fillers and taps |
| Crowding | the length of wire in each tile out of the length of its tracks, for all signal layers or for one. Tracks under the power grid aren't counted as free. It is counted from the finished wires, so it isn't OpenROAD's own forecast |

A click on a cell gives its name, block and place, the wires at it, and the source line, which one more click opens. A click on a wire gives its length, vias, and what it joins. Drag to move; after a
click, scroll to zoom. The keys are the arrows, `+`, `-`, `0` for all of it, and Escape. Only what is in sight is drawn.

A cell's line is the one Gates gives it. Yosys names cells one way in its JSON, which has the lines, and another in its Verilog, which goes to OpenROAD. Both list a block's cells in one order, and that is used
only where every cell's type agrees. Otherwise the block's cells have no line, and the result says so.

As data: `--json` for the numbers, `cells.csv` (each cell's place, area, block, file, line, and why the layout added it) and `nets.csv` (each wire's length by layer, vias and ends).

    python3 explorer.py chip output layout FOLDER cells.csv

A design that doesn't fit fails, with the step, OpenROAD's own words, and what to change. A memory that Gates left whole has no layout here, so it is refused by name: no size is made up for it.

## Layout checks

    python3 explorer.py chip layout_check FOLDER                      the finished layout, held to the process's rules and to the netlist
    python3 explorer.py chip layout_check FOLDER transistors=true        with the rules of the transistor layers too

It writes the final layout file, `route.gds`, with KLayout, and checks it three ways. It needs KLayout's Python package and three scripts of OpenROAD-flow-scripts. The process's rule files are run where they
are, by KLayout's own Python; none is copied here.

| Check | What it covers | What it leaves out |
| --- | --- | --- |
| Rules of the process (DRC) | widths, distances, areas, overlaps and the drawing grid, for the rules in the public file | The transistor layers of sky130hd, unless `transistors=true`. Density, antennas, pads, the seal ring, and every rule that the public file doesn't have |
| Layout against netlist (LVS) | transistors and wires read back from the shapes, against the netlist after routing with the library's own circuits. KLayout takes no notice of the block's ports, so each port is also asked which cells its wire reaches | where power comes in, resistance and capacitance, and whether a wire can carry its current. The wires to cells that are empty in the library's circuits, such as the diodes against charge; the result counts them. asap7 has no files for this, so there the result is never a pass |
| Logic after routing | a solver's proof that each register's and output's next value is what the Gates netlist gives. Swapped inputs that do the same, such as the A and B of an AND, are no fault | which clock each register gets, and all timing |

**A pass isn't sign-off, and nothing here makes a design ready for a factory.** Each fault is listed with its rule in plain words, its place, and the wires there, and is shown in the drawing. `violations.csv` has
all of them. asap7's own power grid and cells break some of its rules, so any layout in it fails here. The result says how many faults are in which part.

### Two things about the layout file

- OpenROAD's router adds small patches of metal where a piece would have less than the least area. `extract_parasitics` drops them from the database. A script that writes its DEF after extraction gets a layout
  that breaks `m3.6` (metal 3 too small), without a word from OpenROAD's own check, which ran before. `flow.tcl` writes the DEF first. The capacitance of those patches isn't in `route.spef`.
- The process's KLayout file puts the last piece of a port's wire on a marker layer only, which isn't metal. The stage copies it to the metal layer. It also gives KLayout the process's own LEF files, since the
  one it names exists only after a whole run of OpenROAD-flow-scripts, and without it the vias are lost.

## What a run leaves behind

One run places and routes. Every stage after it reads that run, so that all of them speak about the same wires. In another stage:

```python
from chipsuite import stages
record, folder = stages.find("layout").module.routed(job)
```

`routed` returns the finished run when the design's files and the gates are the same as then. Otherwise it runs the Layout stage, with the options it had last, and stops with the job that asked. It raises
`Refused`, with the reason, when there can be no layout. The stage itself also takes the last run's files when the netlist, the constraints, the process's files, OpenROAD and `flow.tcl` are the same.

All names below are in `folder`, and are outputs of the stage.

| File | What it is |
| --- | --- |
| `route.def`, `route.odb` | the final layout, with fillers and taps |
| `route.v` | the final netlist, without fillers and taps (the cells in `netlist_leaves_out`) and without power pins |
| `route.cdl` | the same with power and fillers, for the check against the layout. Only if the process has such a file of its cells |
| `route.sdc` | the constraints in use at the end, from OpenROAD's `write_sdc`, with the clock propagated |
| `route.spef` | resistance and capacitance of each wire, extracted from the routed wires, never estimated |
| `floorplan.def`, `place.def`, `clock.def` | the layout after those steps. There is no `clock.def` without a clock |
| `cells.csv`, `nets.csv` | each cell, and each wire, as a table |
| `view.json`, `draw.*.json`, `wires.*.json` | for the drawing. Their form may change |
| `added.json` | `{"added": {name: [cell, step, why]}, "removed": {name: [cell, step]}, "changed": {name: [was, is, step]}}` against the netlist from Gates |
| `router.rpt`, `antennas.rpt`, `congestion.rpt` | what OpenROAD found wrong with its own result. Empty is good |
| `openroad.log` | everything it said |
| `run.json` | the record: all below |

`route.v`, `route.sdc` and `route.spef` are of one state. Read into a fresh OpenROAD after the process's Liberty and LEF, they give the slack this run gave.

**Names.** OpenROAD flattens the blocks. A cell `_12_` in block `u1` of the top is `u1/_12_`, with `/` between the parts, as `separator` says. Every cell from Gates keeps its name, also when it was
exchanged for a stronger one, which `changed` lists. Cells that the layout added are in `added`, with the reason, which is read from the beginning of OpenROAD's name for it.

`run.json`:

| Field | |
| --- | --- |
| `process`, `real`, `corner`, `tool` | `real` is false for a process that nobody makes |
| `liberty`, `lef` | from the folder that holds the processes' folders |
| `rc_rules` | the extraction rules. sky130hd's own file is a link into a kit that isn't fetched, so OpenROAD's test file for the process is used, and its path is given from `~/.local/share/chip-tools` |
| `top`, `clock`, `io_delay_ns` | `clock` is `{port, period_ns, propagated}`, or `null` for a design without one. There is never a made-up period: a design with a clock and no period is refused |
| `gates` | the Gates result it started from: its digest, time, options, and the SHA-256 of its `gates.v` |
| `steps` | `{step, title, seconds, said}`; `said` has OpenROAD's warnings |
| `facts` | such as `setup_slack_ns.route`, `hold_slack_ns.clock`: slack after that step, by OpenROAD |
| `identity`, `reused`, `seconds`, `threads` | the same identity means the same inputs |

Assumed, since a design doesn't say it: 20% of the clock's period is left to what is before each input and after each output, a small buffer drives each input, and each output drives a small load.
