# Adding a stage to the chip design suite

A stage is one step from Verilog to a layout: Check, Simulate, Prove, Gates and so on. Each is a folder in `chip/stages`, found by looking. To add one, or to
write one that is still a promise, work only in its folder: the page, the commands and the kept results come by themselves.

    chip/stages/gates/stage.py       needed: what it is, its tools, and run(job)
    chip/stages/gates/view.js        optional: a drawing of its own
    chip/stages/gates/tests/         its tests, and small designs with a known answer

    python3 explorer.py chip stages --check          everything that is wrong with each stage's description
    python3 explorer.py chip gates FOLDER --json     run it on a design

[`check/stage.py`](../chip/stages/check/stage.py) is the shortest one that works. Copy it.

## stage.py

```python
from chipsuite import Refused
from chipsuite.stages import program

TITLE = "Gates"
ORDER = 50                          # its place in the row
TOOL = "Yosys and a chip process's cell files"
SHOWS = "The cells the design becomes, and their area."            # one plain sentence; all a person sees while the tool is missing
PROVES = "Yosys can turn this design into these cells."            # needed once there is a run()
PROVES_NOT = "The area leaves out wires and empty space, and nothing here was measured on a chip."
OPTIONS = {"flat": {"label": "One piece", "default": False, "about": "one piece instead of a block for each module"}}       # optional; "values" lists what is allowed

def tools():                        # quick, and never installs or downloads
    return [program("yosys", "brew install yosys")]

def run(job):
    d = job.design
    d.check()                       # refuses a design whose chip.json is wrong
    job.say("Turning the design into gates…")
    code, said = job.call([job.tool("yosys"), "-s", script], seconds=600)
    if code is None:
        raise Refused("Yosys took over 10 minutes and was stopped.")
    ...
    return {"status": "pass", "answer": "1,204 cells.", "numbers": [...]}
```

`tools()` returns a `Tool(name, path, version, get)` for each thing the stage needs. `path=None` means it isn't here, and `get` says how to get it. `program(name, get, version_args)`
finds a command on the PATH, in `~/.local/share/chip-tools/bin` (`stages.OWN / "bin"`) and where Homebrew puts things. Files count too: a process's cell files are a `Tool` whose path is
their folder. Without `run`, or while a path is missing, the stage says which tool it needs and what it will show, and nothing else.

## job

| | |
| --- | --- |
| `job.design` | the design. `path`, `top`, `sources()` (its files in order, without the testbench), `includes()`, `parameters`, `defines`, `clock`, `reset`, `reset_low`, `process`, `period_ns`, `bench_files`, `bench_top`, `program`, `modules`. A field the design doesn't say is `None` or empty: ask for it with `Refused`, don't assume one |
| `job.settings` | `chip.json`'s `stages.<id>`, for what only this stage has |
| `job.options` | `OPTIONS`, with what was asked for this time |
| `job.out` | an empty folder for files. Write nowhere else, and never in the design's folder |
| `job.call(cmd, seconds, cwd, env)` | runs a tool: `(exit code, all it said)`. It stops with everything it started when the person presses Stop, or after `seconds`: then the code is `None`. Always use this: what is started another way can't be stopped from the page, only by an agent's tools. A list, never a shell |
| `job.say(text)` | what is happening now, for whoever waits |
| `job.tool(name)` | the path that `tools()` found |
| `job.earlier("gates")` | `(result, folder)` of another stage for these same files. When it hasn't run, failed, or the files changed since, this refuses and says to run it first |

`raise Refused("a sentence", asks(...))` for what a person can put right. `asks` says what would do it, and the page leads there; the command line gets the words to type. So keep `NAME=VALUE` out of the
sentence: `asks("period_ns", 3.6, "twice the slowest path", always="period_ns")` opens Options at that field and offers 3.6 as a suggestion, with its reason; `asks(stage="gates")` offers to run Gates first;
`asks("top", "grid", "why", stage="gates")` offers to run Gates with that. `other=asks(...)` is a second way, and `do="Lay out all 9,000 cells"` the words on a button. A message of a result can carry the same as its `help`. Any other exception is a bug: it goes to the log.

A design's folder can hold somebody else's code. Reading it with a tool is fine; running it (a testbench, a script) is only for a stage that says so with
`RUNS_CODE = True`, as Simulate does: the page then warns of it, and an agent has to ask for it in so many words.

## The result

```python
{"status": "pass",                  # pass, fail, or unknown when it ran and that settles nothing
 "answer": "1,204 cells, 3,310 µm².",                                     # one sentence, the first thing read
 "messages": [{"level": "error", "file": "fifo.sv", "line": 12, "column": 4, "code": "WIDTH", "text": "…", "more": "…"}],
 "numbers": [{"name": "Cells", "value": 1204, "unit": "", "source": "counted"},
             {"name": "Area", "value": 3310, "unit": "µm²", "source": "estimated", "basis": "sky130hd, Yosys 0.72, typical corner"}],
 "tables": [{"title": "By block", "columns": ["Block", "Cells"], "rows": [["fifo", 1204]], "source": "counted"}],
 "views": [{"title": "Open the run", "href": "/rtl/#r=…"}],              # pages of this explorer
 "outputs": [{"file": "netlist.json", "about": "the gates, from Yosys"}], # files in job.out that others may read
 "caveats": ["…"], "printed": "what the tool said, if it helps", "data": {}}      # data: anything for view.js or a later stage
```

**Agents get your stage as it is**, and compare each run with the one before it. For that, keep a number's `name` free of values ("Slack", not "Slack at 3 ns"): the same name, source and basis is the
same number. When `data` has a `period_ns`, `period`, `process` or `corner`, up to three levels deep, or an option is called that, a comparison says so if it changed. Large results belong in `outputs`: `.csv` with a header row can be
searched by column and sorted, `.json` read by place, text by line. `"drawing": True` on an output keeps it out of what an agent is offered, for files that only `view.js` reads.

Only `status` and `answer` are needed. `level` is `error`, `warning` or `info`; `file` may be a whole path. A table's cell may be `{"text": "fifo", "file": "fifo.sv", "line": 3}`, which
leads to the line. The suite adds the tools' versions, the commands, the time, `proves` and `proves_not`, and a digest of the files, so a result can say when it is out of date.

**Rules, held to by the code: a result that breaks one isn't shown.**

- Every number says where it comes from: `counted`, `simulated`, `proven` or `estimated`. An estimate names its basis: the process, the tool's version and the corner.
- There is no `measured`, because nothing here is a chip.
- A number that isn't known is left out. Never a zero, a dash or a guess.
- `fail` is for the design. A tool that can't run is `Refused`.

## view.js

For a drawing that a table can't be, such as a layout. It is loaded when its stage is shown.

```js
export default function draw(host, { result, design, output, goTo, run, KX }) {
  // host: an empty element. output("netlist.json"): a promise of that output's text. goTo("fifo.sv", 12): to that line in the editor
  // run({ signal: "count" }): run this stage again with those OPTIONS, as the Run button does. draw is then called with the new result
  // KX: shell.js's helpers. KX.h(tag, props, ...children) makes elements; never use innerHTML with text from a design or a tool
}
```

It may be `async`. Colours come from the page's variables (`var(--fg)`, `--muted`, `--border`, `--accent`, `--ok`, `--warn`, `--bad`), so that light and dark both work. Text from an output is limited to 20 MB.
`draw` is called again for each new result.

## A run in the RTL views

A stage that has a VCD file, such as a run that breaks a property, can open it there: every signal by cycle, and what was reported.

```python
from chipsuite import verilator
note = verilator.rtl("waves").keep(vcd, source_file, "FIFO: count never passes DEPTH", reports, lambda: "Broken in cycle 9.",
                                   clock=["fifo.clk"], show=["fifo.count", "fifo.push"], strip="fifo.")
views = [{"title": "Open the run in the RTL view", "href": f"/rtl/#r={note['id']}"}]
```

`reports` are `{level, time, file, line, text}`, with the time in the VCD's units. Each gets its `cycle`, and the page opens at the first one whose level is `error`. The function is called after
that, so its sentence can name the cycle. `clock` lists full paths to look for, best first; with none of them, each moment in which something changed is a step. A value is the one just before the
clock's rising edge, which is what the design saw at it. The newest 12 recordings of the RTL views are kept.

## Before it is done

- A small design with a known right answer, and one with a planted fault that the stage must find, as `unittest` files in the stage's `tests` folder. They must pass on `/usr/bin/python3` (3.9).
- `chip stages --check` says nothing about it, with the tool there and with it gone (`PATH=/usr/bin`).
- It says plainly what it doesn't prove.
