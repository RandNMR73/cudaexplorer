# Why is this slow?

One command, one set of agent tools and one editor view, for every kind of hardware in `perf/backends`. They know none of them by name: a new
folder there ([how to add one](../perf/ADDING_HARDWARE.md)) appears in all three. Python 3.10 or later, nothing to install.

## The command

From any folder: `python3 /path/to/cudaexplorer/explorer.py why FILE`. What it prints has that path already, so it can be pasted as it is.

    python3 explorer.py hardware                  what can be explained here, and what the rest needs
    python3 explorer.py hardware "EPYC 9654"      how deep it goes for any processor, known here or not, and the next step
    python3 explorer.py why FILE:FUNCTION         run it and say what limits it
    python3 explorer.py why train.py              a Python file, run as a whole program
    python3 explorer.py why --run COMMAND...      a whole program with its arguments; it can run it twice: see --once
    python3 explorer.py why --last                the newest answer again; nothing runs
    python3 explorer.py history [FILE]            saved answers, with their ids
    python3 explorer.py compare                   the last two answers for one function, or name two ids
    python3 explorer.py query 'SELECT ...'        your own question about an answer or a timeline file, in SQL; only reads
    python3 explorer.py next [ID]                 the bottlenecks in order, and the most each could save; nothing runs
    python3 explorer.py record --run COMMAND...   a light recorder for as long as the program runs, into a history (PERF_ALWAYS.md)
    python3 explorer.py guard | bisect            is this version slower than an earlier commit; which commit made it slower
    python3 explorer.py optimize | try | attempts | limit | finish     change the code and prove each gain (OPTIMIZE.md)
    python3 explorer.py causal | scaling | sweep               what a faster line, more threads, larger input or a setting would change (PERF_CAUSAL.md)

Any Linux machine, whatever its processor: [PERF_LINUX.md](PERF_LINUX.md). A file from another tool: [PERF_TRACE.md](PERF_TRACE.md). A chip nobody here has:
[PERF_MODEL.md](PERF_MODEL.md). Whole programs on this Mac, with every overhead by name: [PERF_WHOLE.md](PERF_WHOLE.md). `hardware` lists the languages that were tried. For a program that macOS
protects, such as `/bin/sh`, there are only totals. Versions of a program over time: [PERF_ALWAYS.md](PERF_ALWAYS.md).
The GPU of this Mac, for `.metal` files and programs that use Metal: [PERF_METAL.md](PERF_METAL.md).

The first line is the answer. Below it: the cost and how far it is from the least possible, the causes as shares of the time with what is
unexplained, the costliest lines, the units when there is more than one, what to try with its predicted range, and what to keep in mind.

| Option of `why` | |
| --- | --- |
| `--on BACKEND` | the hardware, when more than one takes the file. If only one of them is ready and free, that one is used. A whole program runs on this computer unless this says otherwise |
| `--target ID` | a chip or build that `hardware` lists |
| `--threads N` | how many run in parallel |
| `--set name=value` | an argument's value, or an array's length; repeatable |
| `--flags='-O2 -std=c++17'` | for a C or C++ file: the compiler's flags. A nearby `compile_commands.json` is used by itself; yours come after its flags ([more](PERF_CPU.md#flags)) |
| `--record` | for a C or C++ function: record the counters even when nothing is left for them to explain |
| `--once` | with `--run`: start the program one time only. For anything that sends, writes, deletes or charges ([why](PERF_WHOLE.md)) |
| `--window A:B` | with `--run`: measure only from A to B seconds after the start; `--stop-after` ends the program there |
| `--pid N` | a program that is running already; `--for S` says how many seconds ([what it can see](PERF_ALWAYS.md#a-program-that-is-running-already)) |
| `--json` | the whole record ([its format](../perf/FORMAT.md)), alone on stdout |

A program that ends with an error is told as that: its exit code, the last it said and, for a file run on its own, the data it couldn't open, with a command that runs
it beside its data. `why` then exits with 1. With `--once` it still says where the time went until then. Every command an answer prints has full paths, so it works from
any folder.

Every number says where it comes from: `measured`, `sampled`, `translated`, `modelled`, `simulated` or `recorded`. A modelled one is not a measurement.

`compare` takes two records of the same function, inputs, machine and kind of number, and refuses anything else. The code may have changed; that
is what it is for. Two copies of a file count as the same when they have the same name. When the two runs' spreads overlap it says there is no
clear difference. This profiler's own work has a row of its own, so it never looks like a change in the program. They are separate runs, so on a busy machine run each again before believing a small one.

Records are JSON files in `~/.cache/kernel-explorer/records`, or `$KERNEL_EXPLORER_HOME/records`, readable only by you. Nothing removes old ones;
delete any you like. They hold paths, function names and results, and not the source.

**Hardware that costs money** is refused with its cost, unless you type `y` when asked at a terminal. There is no option that answers for you.

## For agents

`perf/mcp.py` is an MCP server over stdio. The client starts it and it ends with the client. Most clients take this in their MCP settings:

    {"mcpServers": {"perf": {"command": "python3", "args": ["/path/to/perf/mcp.py"]}}}

For Claude Code: `claude mcp add perf -- python3 /path/to/perf/mcp.py`.

| Tool | |
| --- | --- |
| `hardware` | what there is, whether it is ready, its cost and its targets; with `name`, how deep it goes for any processor and the next step |
| `explain` | runs a function and gives a summary with the record's id |
| `read_record` | one part of a record, in pages, and for one unit if asked |
| `look` | single cycles of a record, for hardware that keeps them, such as [RTL](PERF_RTL.md): pipeline rows and signals |
| `compare` | what changed between two records |
| `flame` | memory and time in a whole program, by path of calls, by line or by function, and what changed since an earlier answer |
| `history` | saved records |
| `query` | your own question, as one SQL `SELECT` over a record or a timeline file: see below |
| `next_steps` | a record's bottlenecks in order, with the most each could save |
| `start_goal`, `try_change`, `goal`, `state_limit`, `finish_goal` | make it faster and prove it: [OPTIMIZE.md](OPTIMIZE.md) |
| `what_if`, `sweep` | what a faster line would gain, and what more threads, larger input or another setting change, by experiment: [PERF_CAUSAL.md](PERF_CAUSAL.md) |
| `instruction`, `find_instructions` | an instruction's forms, bits and times, or a search for one. From every [instruction set](../isa/ADDING_AN_ISA.md) in the project |
| `close_up` | one bottleneck closely: a loop cycle by cycle, a core, the caches, the network on the chip, waves, warps, a timeline. `next_steps` names the view and its arguments |
| `forms` | every form the compiler took a file through, one form or pass at a time, in pages ([lower/ADDING.md](../lower/ADDING.md)) |
| `designs`, `run_stage`, `stage_job`, `stage_result`, `compare_runs`, `change_design` | design a chip from Verilog, stage by stage: [CHIP_SUITE.md](CHIP_SUITE.md#the-agent-tools) |

`close_up` answers with a page of text and its source; `part` gives the data behind it, one place at a time. Its views are found in each hardware folder's
`closeups.json`; `perf/closeups.py` says how to add one. Only the options named there get through, so nothing that costs money can be reached.

`query` (Python 3.11 or later) puts a saved answer, or a timeline file named with `--timeline`, in a database in memory for one question. Without a question it lists the tables
and their columns. It can only read: SQLite refuses everything else, so a question can't write, open another file or load code. It is stopped after 5 seconds and gives at most
200 rows (2,000 with `--limit`), each text cut to 500 characters, and says when it left something out. Which spans of two units overlapped most, for example:

    python3 explorer.py query --timeline run.json 'SELECT a.name, b.name, sum(min(a.end, b.end) - max(a.start, b.start)) AS s FROM spans a JOIN spans b
        ON a.unit < b.unit AND a.start < b.end AND b.start < a.end GROUP BY 1, 2 ORDER BY s DESC LIMIT 10'

No argument approves a cost. An agent is told the cost and that a person has to run it. This stops an agent that asks; it is not a wall
against one that has a terminal of its own. Explanations run one at a time, each in its own process, and can be cancelled.
The server answers revision 2026-07-28 of the protocol, which has no handshake, and 2025-11-25, 2025-06-18 and 2024-11-05, which begin with `initialize`.

## On a page

**Profiler**, first in every explorer's bar (`/profile/`), opens every saved answer: the biggest bottleneck, where it is, why, the most that fixing it could save and what to
try; what changed since the run before; all the time by cause, with what is unexplained; the run over time; and the calls and lines behind each cause. What a backend doesn't
give is shown as "Not known". It can also run a whole program: see [PERF_WHOLE.md](PERF_WHOLE.md#the-page). `/profile/#id=ID` opens one answer and runs nothing.

## In Neovim

Needs Neovim 0.10 or later. Add the folder `perf/nvim` to your configuration, by one of these:

    vim.opt.rtp:append('/path/to/perf/nvim')              -- in init.lua, before plugins load
    { dir = '/path/to/perf/nvim' }                        -- as a lazy.nvim plugin

| | |
| --- | --- |
| `:PerfWhy` | explain the function under the cursor, in the background |
| `:PerfWhy NAME` | explain that one |
| `:PerfWhy!` | save the file first; what runs is the file on disk |
| `:PerfClear` | remove the marks and the window, and stop a run |

Each costly line gets its share, main cause and source at its end, and a small window has the answer. The cursor stays where it is. After an edit
the marks say they are from before it. The function is found with Neovim's syntax tree when there is a parser for the language, and by the look of
the lines when there isn't; give the name if it picks the wrong one.

Optional settings, with what they are when left out:

    require('perfwhy').setup({
      on_save = false,      -- true: run again after a save, in buffers where you have used :PerfWhy
      args = {},            -- for every run, such as { '--threads', '4' }
      lines = 10,           -- the most lines to mark
      window = true,        -- the window with the answer; errors show there too
      cmd = { 'python3', '/path/to/perf/cli.py' },
    })

## Tests

    python3 perf/tests/test_front.py
    python3 perf/tests/test_attempts.py

It makes a toy kind of hardware in a temporary folder, so it needs no real one and no network. The editor part is skipped without `nvim`.
