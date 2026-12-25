# The chip design suite

Your own Verilog, from the first line to a layout, one stage at a time. Each stage says what it found, what that shows and what it doesn't.

![The stages in a row, the files of a design, and a testbench that failed, at its line and cycle](chip-suite-dark.jpg)

    python3 explorer.py chip new ~/designs/counter          a folder with a small working design to change
    python3 explorer.py chip check ~/designs/counter        errors and warnings at their lines
    python3 explorer.py chip simulate ~/designs/counter     run its testbench
    python3 explorer.py chip open ~/designs/counter         the page

On the page, a stage that can't go on offers what would help: the stage it needs first, as a button that then goes on by itself, or the field it needs, open and ready to type in. A value beside it is a suggestion,
and says where it is from. Back and Forward go through the stages and designs you looked at, and an address opens the same stage again.

`--json` gives data. The exit code is 0 for a pass, 1 for a fail, 2 when it settled nothing or couldn't run. `python3 explorer.py chip --help` has every command. The page is at `/chip/` in the explorer.

## The stages

| | | Needs | Works |
| --- | --- | --- | --- |
| Write | the files, and what was read from them | nothing | yes |
| Check | every error and warning, at its line | Verilator 5 | yes |
| Simulate | whether the testbench passes, each failure at its line and cycle, every signal | Verilator 5 and a C++ compiler | yes |
| Prove | a property holds in every run, or the shortest run that breaks it | Yosys, SBY, Z3 | yes |
| Gates | the cells, their count and area | Yosys and a process's cell files | yes |
| [Layout](CHIP_LAYOUT.md) | floorplan, placement, clock tree, wires | OpenROAD | yes |
| [Layout checks](CHIP_LAYOUT.md#layout-checks) | design rules, layout against circuit | KLayout | yes |
| [Timing](CHIP_TIMING.md) | the fastest clock, slack, and the line that limits it. Straight after Gates, or with a layout's wires | OpenSTA, in OpenROAD | yes |
| [Power](CHIP_POWER.md) | the energy of a simulated run, by line, block and moment. Straight after Gates and Simulate, or with a layout's wires | OpenSTA, in OpenROAD | yes |

`python3 explorer.py chip stages` says which of the tools are on this computer. Nothing is installed for you. [CHIP_STAGES.md](CHIP_STAGES.md) says how to add a stage.

**Nothing here is a measurement of a chip.** Cycles are simulated. Area, speed and power, when their stages work, are estimates for one named process, tool version and corner.

## A design

A folder with `.sv` or `.v` files. That can be all: the top module is the one no other uses, files with `tb` or `test` as a word of their name are the testbench, and a clock called `clk` or `clock` and a reset called
`rst` or `reset` are found by name. The page and `chip show` say what was guessed. `chip.json` says it outright, and every field is optional:

```json
{
  "title": "FIFO",
  "about": "One line for the page.",
  "top": "fifo",
  "files": ["types.sv", "fifo.sv"],
  "include": ["include"],
  "clock": "clk",
  "reset": "!rst_n",
  "parameters": {"DEPTH": 16},
  "defines": {"FAST": 1},
  "testbench": "fifo_tb.sv",
  "process": "sky130hd",
  "period_ns": 10,
  "small": "fifo (DEPTH=4)",
  "stages": {"gates": {}}
}
```

| Field | |
| --- | --- |
| `files` | the design's files, in the order tools read them, without the testbench. Left out: every source file, packages first |
| `include` | folders for `` `include ``. The design's own folder always counts |
| `reset` | a `!` in front means it resets when low |
| `parameters` | values for the top module's parameters. A testbench gets those it has parameters of the same name for, and passes them on. Simulate says when one didn't reach the design |
| `testbench` | a file, or `{"files": ["a_tb.sv", "model.sv"], "top": "a_tb"}` |
| `process`, `period_ns` | for the stages after Prove: which chip process, and the clock period to aim for |
| `small` | a block, with parameters if it needs any, that slow stages can be tried on first. Layout offers it before it starts on a large one |
| `stages` | settings that only one stage has, by its id |
| `program` | instead of a testbench, for a design with a `design.py` for [the RTL views](PERF_RTL.md): the program to run, as [Abacus](CHIP.md) has |

Two designs come with the explorer, to run and to copy: a FIFO with a testbench, and Abacus, whose [parameters have a page of their own](CHIP.md).

**For an agent:** edit the files with whatever you use; every command reads them afresh. Run `check` until it passes, then `simulate`. After a failure, `python3 explorer.py rtl signals last 10 40 'dut.*'`
shows the signals around its cycle. The page shows your edits when the person comes back to it.

### The agent tools

[`perf/mcp.py`](PERF.md#for-agents) offers the suite to any agent, with every stage there is; a new stage needs nothing more. Without MCP, `python3 explorer.py chip agent TOOL JSON` is the same thing, and
`chip agent` alone describes them all.

| Tool | |
| --- | --- |
| `designs` | the designs and stages, which stage can run here and what is missing; one design with its last results; one of its files |
| `run_stage` | runs a stage and says what changed since its last run. After `wait` seconds (20) it answers with a job instead, and the run goes on |
| `stage_job` | waits for a job, or stops it with everything it started |
| `stage_result` | the last result: a summary, then one place in it or one of its files at a time. Text by line or by words, `.csv` by column and in order, `.json` by place |
| `compare_runs` | two runs side by side: numbers, messages, and what changed in files, options and aims |
| `change_design` | replaces a piece of text in a file of a design on the list, or adds a file. Your own editor does as well |

To improve a design, go round this: change one thing, `run_stage` with a `note` of what it was, read `since_last`, keep it or undo it.

    python3 explorer.py chip agent run_stage '{"design": "/me/counter", "stage": "gates", "note": "narrower counter"}'
    python3 explorer.py chip agent compare_runs '{"design": "/me/counter", "stage": "gates", "diff": true}'

- The newest 30 runs of each stage keep their numbers, messages, options and source. Only the newest keeps its tables and files.
- Two numbers are subtracted only when they have the same name, source and basis; nW and µW are brought together. The others are listed with the reason. A comparison says so when more than one thing
  changed, when nothing did, and when the clock period aimed at isn't the same.
- **`run_stage` runs a design's own code, without a sandbox, only when `run_code` is true** as well. It is an explicit word from the agent, not a wall: an agent with a terminal can run anything.
- Runs of different stages can go on at the same time. They end when the agent's program does. An agent on the command line can leave one going by itself.

## Testbenches

Ordinary SystemVerilog, with its own clock and delays. It passes when it reaches `$finish` with no failed `assert`, no `$error`, no `$fatal` and no `$stop`. The run goes on after a failure, to 50
of them. A testbench with none of those checks gets no pass: it only shows that the design runs. It is stopped after 60 seconds (`seconds=600` for longer).

It runs in a folder of its own with links to the design's files, so `$readmemh("data.hex")` works, and a file it makes is thrown away.

**Open the run in the RTL view** shows every signal by cycle, at the first failure. A value there is the one just before the clock's rising edge, which is what the design saw. There are no reasons for waits,
as Abacus has, since nobody has said what this design's signals mean; [a description](PERF_RTL.md#add-a-design) can. Recordings stop at 80 MB of changes, and arrays of over 32 elements aren't in them.

Verilator knows only 0 and 1. A signal that was never set shows a value here where real hardware, or a four-state simulator, would show an unknown.

## What it touches

- Reading, checking and showing a design runs none of its code. **Simulate runs it**, with your rights and without a sandbox, and only when you press the button or give the command. Run only code you trust.
- The page writes only when you save, and only source files inside the design's folder, following no link out of it. When a file changed on disk since it was opened, saving is refused, and you choose which to keep.
- Like every page here it answers only on this computer, and only to a page that has its key. Saving, adding a design and running are also refused unless one of the explorer's own pages, opened by you, asks.
- Results are in `~/.cache/kernel-explorer/chip`, the newest of each stage for each design, with what the 30 before it are compared by, which includes the design's source. A result says when the files have changed since.

## Checks

    python3 chip/tests/test_suite.py            the designs, saving, the stages' rules, Check and Simulate: about a minute
    python3 chip/tests/test_agent.py            the agent tools, and stopping runs, a real simulation among them: about a minute
    python3 chip/tests/test_suite_page.py       the page, in a Chrome of its own

`chip/tests/planted` has a design with an error in its Verilog and one that fails its testbench; the tests want the right line and the right cycle of each.
