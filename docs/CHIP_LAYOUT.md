# Layout

OpenROAD places the cells that the Gates stage made and routes the wires between them: a floorplan with a power grid, placement, a clock tree, routing, fillers, and each wire's resistance and
capacitance.

    python3 explorer.py chip layout FOLDER                                     with the clock in chip.json's period_ns
    python3 explorer.py chip layout FOLDER period_ns=4 utilisation=60          another clock, and a tighter floorplan
    python3 explorer.py chip gates FOLDER process=asap7                        the process is chosen there, and Layout goes on from it

It needs OpenROAD (tried with commit 5081f51) and the process's folder from OpenROAD-flow-scripts, which the Gates stage describes. Scripts of the process are run from there. None is copied here.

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
