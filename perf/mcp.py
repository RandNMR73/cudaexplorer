"""An MCP server over stdio, so an agent can ask why something is slow. Standard library only.

    python3 perf/mcp.py        started by the agent's own client; docs/PERF.md says how to add it

Checked against modelcontextprotocol.io on 2026-12-23. The current revision, 2026-07-28, has no handshake: each request carries its
version in `_meta`. Earlier ones begin with `initialize`, and most clients still do, so both are answered here.

An explanation runs in a process of its own (cli.py), one at a time so that they don't disturb each other's timing. It can be
cancelled, and a program that crashes takes nothing else with it. No tool argument approves a cost: only a person at a terminal can.
"""
from __future__ import annotations

import contextlib
import json
import os
import queue
import shlex
import signal
import subprocess
import sys
import threading
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import attempts  # noqa: E402
import reach  # noqa: E402
import cli  # noqa: E402
import closeups  # noqa: E402
import energy  # noqa: E402
import flames  # noqa: E402
import record  # noqa: E402
from always import commands  # noqa: E402

MODERN = ("2026-07-28",)
LEGACY = ("2025-11-25", "2025-06-18", "2024-11-05")
META = "io.modelcontextprotocol/"
SERVER = {"name": "perf-explorer", "version": "1.0.0"}
RUN = [sys.executable, str(Path(__file__).resolve().parent / "cli.py")]
GAINS = [sys.executable, str(Path(__file__).resolve().parent / "gains.py")]
ATLAS = [sys.executable, str(Path(__file__).resolve().parents[1] / "isa/cli.py")]          # finds every instruction set itself
CHIPS = [sys.executable, str(Path(__file__).resolve().parents[1] / "chips/cli.py")]       # finds every chip itself
SUITE = Path(__file__).resolve().parents[1] / "chip/chipsuite/tools.json"                  # the chip design suite: its tools describe and check themselves
FORMS = [sys.executable, str(Path(__file__).resolve().parents[1] / "lower/cli.py")]
JOB = [sys.executable, str(Path(__file__).resolve().parents[1] / "job/cli.py")]
HELP = ("Says why a function is slow on the hardware here, from evidence. Call explain with an absolute path, then read_record for the parts "
        "you need. Every number has a source: measured, sampled, translated, modelled, simulated or recorded; never report a modelled "
        "number as a measurement, and always pass on `unexplained` and the caveats. "
        "To make a program faster: start_goal once, read `next` in its answer, change the code yourself, call try_change, and repeat. The goal is the hardware's limit, not the first gain: `reach` says how close it is after every change, and `stop` when to end. Then finish_goal gives the gain to report, and short of the limit it asks what holds it. "
        "To read what a compiler made of a file at any step, call forms. When a program has several threads, call what_if before you change it: the time a line takes isn't the time it would save. For what a chip is made of call chip, and to time a few instructions here call ask_chip. "
        "To design a chip from Verilog, call designs: it lists the stages from source to layout. Then run_stage, change one thing, run_stage again, and read since_last.")
PARTS = ("summary", "target", "subject", "workload", "metric", "limit", "causes", "units", "moves", "spans", "stages", "operations", "overheads", "device_time", "counters", "series", "steps", "labels", "part", "lines", "energy", "advice", "caveats")


def tool(name, title, about, props, required=(), runs=False):
    return {"name": name, "title": title, "description": about,
            "inputSchema": {"type": "object", "properties": props, "required": list(required), "additionalProperties": False},
            "annotations": {"readOnlyHint": not runs, "openWorldHint": runs}}


STR, ID = {"type": "string"}, {"type": "string", "description": "a record's id from explain or history, or \"last\""}
LABEL = {"type": "object", "additionalProperties": {"type": ["string", "number", "boolean"]}, "description": "names and values it was recorded with"}
SEARCH = {"program": {**STR, "description": "part of a program's or file's name"}, "version": {**STR, "description": "the beginning of a commit or version name"}, "function": {**STR, "description": "only what this function had a part in"},
          "since": {**STR, "description": "2026-12-24, 2026-12-24T15:30, or how long ago: 6h, 7d"}, "until": STR, "label": LABEL}
BENCH = {"command": {"type": "array", "items": STR, "minItems": 1, "description": "the benchmark and its arguments, named from the folder, not by the checkout's whole path"}, "folder": {**STR, "description": "the absolute path of the folder in the git "
         "repository to run it in"}, "build": {**STR, "description": "a command to run first in each clean checkout, such as make -j4"}, "by": {"type": "string", "enum": ["auto", "time", "instructions"], "description": "auto when left out: "
         "time, or instructions when the computer is too busy"}, "safe_to_repeat": {"type": "boolean", "description": "true only if the command can run many times: it sends, deletes and charges nothing"}}
BY = {"type": "string", "enum": ["time", "energy"], "description": "time when left out. energy ranks and judges by joules, where they are known, and is refused where not"}
TOOLS = [
    tool("hardware", "List hardware, or how deep it goes for one", "The kinds of hardware this can explain, whether each can run here, what it needs if not, what it costs, "
         "the files it takes and its targets. With name: how deep this goes for that processor, known here or not. `depth` is what works today (null for a name nobody here knows), each of `ways` says what it can and can't tell, whether it was ever checked on the real chip "
         "(`state`), what it `needs`, and the command; `next` is the step that goes deeper. Pass on `state` and `cannot`: never claim more for a chip than they do.",
         {"name": {**STR, "description": "any processor, as people call it: EPYC 9654, Graviton4, Arc B580, Groq LPU"}}),
    tool("explain", "Explain a function", "Builds and runs the function on this computer, or as the chosen hardware does, and says what limits it: a short "
         "summary with the record's id. Takes seconds. A command can be run twice: always give once=true for one with side effects. "
         "Hardware that costs money is refused; tell the person the cost and leave running it to them.",
         {"file": {**STR, "description": "absolute path of the source file; leave out with command"},
          "command": {"type": "array", "items": STR, "minItems": 1, "description": "instead of file: a whole program in any language and its arguments, run as it is, on this computer unless on names other hardware. Where hardware says runs: 2, this runs the program twice unless once is true"},
          "once": {"type": "boolean", "description": "with command: start it one time only. Set it for anything with side effects: a program that sends, writes, deletes, installs, "
                                                     "deploys or charges, or when you don't know. The answer then has no time without the profiler, and all the rest"},
          "window": {"type": "array", "items": {"type": "number", "minimum": 0}, "minItems": 2, "maxItems": 2, "description": "with command: record only from the first to the second of these seconds "
                     "after the start, at most 300 apart, of a run of any length, such as [60, 90] for a training job or a server. It starts one time. Only where hardware says window: true"},
          "stop_after": {"type": "boolean", "description": "with window: stop the program once the window is recorded. Without it this answers only when the program ends by itself, so set it for a server"},
          "pid": {"type": "integer", "minimum": 2, "description": "instead of file or command: a program of this user that is running already. Looked at from outside and left running. Only where hardware says "
                  "attach: true. Says where its busiest thread stood, not what held it up; Python functions don't show"},
          "seconds": {"type": "number", "minimum": 1, "maximum": 300, "description": "with pid: how long to look, 5 when left out"},
          "folder": {**STR, "description": "with command: the absolute path of the folder to run it in"},
          "function": {**STR, "description": "the function to explain; the hardware chooses when left out"},
          "on": {**STR, "description": "a name from hardware, needed when more than one takes the file"},
          "target": {**STR, "description": "a target id from hardware"},
          "threads": {"type": "integer", "minimum": 1, "description": "how many run in parallel"},
          "flags": {**STR, "description": "with a C or C++ file: the compiler's flags, such as -O2 -std=c++17 -I/path/include. They come after those of the project's compile_commands.json, if it has one, which is found by itself"},
          "inputs": {"type": "object", "additionalProperties": {"type": ["number", "string", "boolean"]},
                     "description": "argument name to its value, or to an array's length"}}, runs=True),
    tool("read_record", "Read part of a record", "One part of a saved record, so the whole need not be loaded. Lists come in pages; next_offset says where to go on.",
         {"id": ID, "part": {"type": "string", "enum": list(PARTS)},
          "unit": {**STR, "description": "for units, moves and spans: only this unit"},
          "offset": {"type": "integer", "minimum": 0}, "limit": {"type": "integer", "minimum": 1, "maximum": 500, "description": "50 when left out"}}, ["id", "part"]),
    tool("look", "Look at single cycles", "What happened between two cycles of a saved record, for hardware that keeps them (its caveats say so); anything else is refused. "
         "Start with longest, which finds the longest wait and names its signals.",
         {"id": ID, "what": {"type": "string", "enum": ["longest", "pipeline", "signals", "names"],
                             "description": "pipeline: each instruction's stages and waits; signals: the changes of `names`; names: every signal there is"},
          "from": {"type": "integer", "minimum": 0}, "to": {"type": "integer", "minimum": 1, "description": "for pipeline and signals; a few hundred cycles at a time"},
          "names": {**STR, "description": "for signals: names with spaces between them"}, "unit": {**STR, "description": "for pipeline: only this unit"},
          "line": {"type": "integer", "minimum": 1, "description": "for longest: only this source line"},
          "cause": {**STR, "description": "for longest: only this cause"}}, ["id", "what"]),
    tool("compare", "Compare two records", "What changed between two saved records of the same work on the same machine; anything else is refused. "
         "cost_ratio is B over A, so below 1 is faster. In causes, `profiler` is this profiler's own work, not the program's. `energy` has the joules before and after, and a warning when one is faster but uses more.", {"a": {**ID, "description": "the earlier record's id"}, "b": {**ID, "description": "the later record's id"}}, ["a", "b"]),
    tool("flame", "Where memory and time went, by path of calls", "For a saved answer about a whole program, without running anything: the largest paths of calls, or lines, for one amount. width: peak is memory held at the peak moment, end is memory still held at exit "
         "(not always a leak), bytes and count are all allocations over the run (churn), time is the way from start to end busy is processor time over all threads, and copied is what was copied from memory to memory. Memory by calls is sampled: each row's `error` is its range, 19 times in 20. `memory` says what the whole "
         "footprint was made of, with what is unexplained. With against, what changed since an earlier answer.",
         {"id": ID, "width": {"type": "string", "enum": list(flames.ORDER), "description": "peak when left out"},
          "by": {"type": "string", "enum": list(flames.BY), "description": "path: whole ways down to the allocation, outermost first; line: your own line that asked, whatever led there; function: everything under each function"},
          "find": {**STR, "description": "only paths with this text in a function or file"}, "at": {"type": "number", "description": "instead of width: memory held this many seconds after the start"},
          "against": {**STR, "description": "an earlier answer's id, of the same command: what changed from it to id"}, "limit": {"type": "integer", "minimum": 1, "maximum": 200, "description": "rows, 10 when left out"},
          "fold": {"type": "array", "items": STR, "maxItems": 20, "description": "charge these to whoever called them: library (all libraries), system, or part of a library's name. Totals stay the same"},
          "hide": {"type": "array", "items": STR, "maxItems": 20, "description": "leave out every path through these functions, by whole name. `hidden` says how much that was; total and shares are without it"}}, ["id"]),
    tool("query", "Ask a saved record or a timeline your own question", "One read-only SQL SELECT (SQLite) over a saved record, or over a timeline file another tool saved, for what the other tools don't answer: adding up, grouping, "
         "what overlapped with what. Call it without sql first: it lists the tables, their columns and how many rows each has. Runs nothing. It is stopped after 5 seconds.",
         {"id": {**STR, "description": "a saved record's id"}, "timeline": {**STR, "description": "instead of id: absolute path of a timeline file (Chrome's format, Helion, Intra-Kernel Profiler, .mkprof)"},
          "sql": {**STR, "description": "one SELECT, or WITH ... SELECT"}, "limit": {"type": "integer", "minimum": 1, "maximum": 2000, "description": "rows, 200 when left out"}}),
    tool("recorded", "Programs recorded over time", "The history of the light recorder and of other profilers' files, without running anything. what: versions lists programs and versions with their usual time; functions gives where "
         "processor time went over all runs that fit; change compares a with b: slower, faster or can't tell, with the functions and lines that explain it and the commits that touched them. can't tell is an answer: don't report it as no change.",
         {"what": {"type": "string", "enum": ["versions", "functions", "change"]}, **SEARCH, "a": {**STR, "description": "for change, the earlier side: a version, or two times such as 14d..7d"},
          "b": {**STR, "description": "for change, the later side, such as 7d.."}, "limit": {"type": "integer", "minimum": 1, "maximum": 200, "description": "rows, 20 when left out"}}, ["what"]),
    tool("record_program", "Record a program for as long as it runs", "Runs a command one time with a light recorder in it and puts the profile into the history (read it with recorded). For long or repeated runs; for one answer about why a "
         "program is slow use explain. Returns when the program ends.",
         {"command": {"type": "array", "items": STR, "minItems": 1}, "folder": {**STR, "description": "the absolute path of the folder to run it in"}, "version": {**STR, "description": "the git commit of the folder when left out"},
          "label": LABEL}, ["command", "folder"], runs=True),
    tool("guard", "Is this version slower than an earlier commit", "Runs a benchmark many times in turns, in the folder's version as it is now and in an earlier commit (in a temporary git worktree, the checkout isn't touched), until it is clear whether it got more than "
         "`limit` percent slower. verdict: slower, ok or can't tell, with the reason, the functions and lines and the likely commits. The command must be safe to run about 100 times. Takes minutes.", {**BENCH,
          "against": {**STR, "description": "the earlier commit, such as main or HEAD~1"}, "limit": {"type": "number", "minimum": 0, "description": "percent, 3 when left out"},
          "minutes": {"type": "number", "minimum": 0.1, "maximum": 120, "description": "10 when left out"}}, ["command", "folder", "against", "safe_to_repeat"], runs=True),
    tool("find_slower_commit", "Which commit made it slower", "Searches the commits between good and bad for the one from which on a benchmark is slower, in temporary git worktrees. Checks first that bad is slower at all, leaves out commits that don't build, "
         "and runs the one it finds against the commit before it. Takes many minutes.", {**BENCH, "good": {**STR, "description": "an earlier commit where it was fast"}, "bad": {**STR, "description": "HEAD when left out"}},
         ["command", "folder", "good", "safe_to_repeat"], runs=True),
    tool("history", "List saved records", "Saved answers, the newest first.",
         {**{k: v for k, v in SEARCH.items() if k != "label"}, "file": {**STR, "description": "only this file, as an absolute path"}, "limit": {"type": "integer", "minimum": 1, "maximum": 200, "description": "20 when left out"}}),
    tool("next_steps", "What to fix next", "For a saved record, without running anything: the bottlenecks in order, each with its share of the time, where it is, the evidence, what to try, and `at_most`, the most that fixing it "
         "could save. at_most is arithmetic, not a prediction: a cause with 40% of the time can't save more than 40% by itself, which is `alone`. Where the prediction for a change says that it makes the rest quicker too, `at_most` goes that far. `aside` is time that no change to the program can save: this profiler's own, and other programs'. `lines` is the same for the costliest lines, all their causes together. `limits` is how near the hardware's least possible time it is, or \"not known\".",
         {"id": ID, "by": BY}, ["id"]),
    tool("start_goal", "Begin making a program faster", "Begins a record of attempts for one program or function: runs it as it is, checks that its results are right, times it several times and explains it. "
         "The goal is the least time the hardware allows, unless a person set another with until. `reach` has two limits: `now`, for the work the program does as it is, and `task`, for the least work the task needs, known only when somebody states it with state_limit. "
         "The answer has `next` (bottlenecks in order) and the goal's id. Then edit the code yourself and call try_change. Nothing here edits your files. "
         "Give file with function, or command with folder and safe_to_repeat. Always give one check: check, same_output or expected_file. Takes from seconds to minutes: a command runs about 14 times.",
         {"file": {**STR, "description": "absolute path of a source file whose function to improve; leave out with command"},
          "function": {**STR, "description": "with file: the function"},
          "command": {"type": "array", "items": STR, "minItems": 1, "description": "a whole program and its arguments, such as [\"python3\", \"report.py\"]. It stays the same for every attempt. No shell, so no pipes"},
          "folder": {**STR, "description": "absolute path of the folder the program is in, needed with command. It is copied (up to 200 MB), so that later versions can be timed beside this one"},
          "safe_to_repeat": {"type": "boolean", "description": "needed with command, and with file when there is no function. true: running it many times does no harm. false: it sends, writes elsewhere, deletes, installs or charges, or you don't know; it then starts "
                                                               "one time for each attempt, and no gain can be told from noise"},
          "check": {"type": "array", "items": STR, "minItems": 1, "description": "a command that exits with 0 only when the results are right, such as [\"python3\", \"test.py\"]. Run in the folder, one time for each attempt"},
          "same_output": {"type": "boolean", "description": "true: what the command prints must stay exactly the same. Good for a program that prints its results"},
          "expected_file": {**STR, "description": "absolute path of a file that holds what the command must print"},
          "build": {"type": "array", "items": STR, "minItems": 1, "description": "a command that builds the program, such as [\"make\"]. Run before every attempt"},
          "on": {**STR, "description": "a name from hardware. A command runs on this computer when left out"}, "target": {**STR, "description": "a target id from hardware"},
          "threads": {"type": "integer", "minimum": 1, "description": "with file: how many run in parallel"},
          "flags": {**STR, "description": "with a C or C++ file: the compiler's flags, such as -O2 -std=c++17 -I/path/include. They come after those of the project's compile_commands.json, if it has one, which is found by itself"},
          "inputs": {"type": "object", "additionalProperties": {"type": ["number", "string", "boolean"]}, "description": "with file: argument name to its value, or to an array's length"},
          "aim": {"type": "string", "enum": ["time", "memory"], "description": "with command: memory makes it a goal to hold less at the peak. The verdicts are then smaller and larger, and time is only noted. time when left out"},
          "runs": {"type": "integer", "minimum": 1, "maximum": 100, "description": "timings of each version; 5 for a command. 15 or more make a small gain clearer"},
          "by": BY,
          "until": {"type": "number", "exclusiveMinimum": 0, "description": "a cost that is good enough, in the cost's own unit (seconds for a command). Only when the person gave one; it is never the limit"},
          "note": {**STR, "description": "what the goal is, in your words"}}, runs=True),
    tool("try_change", "Measure a change", "Call it after you edited the code, with one change at a time. It builds, checks the results, times the new code beside the best version so far, in turns, explains it, and keeps the attempt "
         "whatever came of it. verdict: faster; slower; unclear (the difference is inside the noise, so it is not a gain); wrong (it broke: never a gain, however fast); for a goal by energy, less or more. `energy.warning` says when time and energy went opposite ways. Only a gain becomes the new best; after any other, "
         "put the files back from best_files before the next idea, unless you want to keep building on it. Code that was already tried is refused. The answer lists every attempt, what to do next, `reach` (the percent of the limit reached, with its arithmetic; not known when a part isn't) and `stop`. "
         "When a change removes work the limit falls too, so the percent can fall after a real gain: `reach.before` then has the old limit. After several attempts without a gain, make another kind of change: kinds_not_tried lists them.",
         {"note": {**STR, "description": "what you changed and why, in a few words. Kept, so that nobody tries it twice"},
          "cause": {**STR, "description": "the id of the bottleneck in next that this is meant to fix"},
          "kind": {"type": "string", "enum": list(reach.KINDS), "description": "what kind of change it is. " + "; ".join(f"{k}: {w}" for k, w in reach.KINDS.items()) + ". finish_goal asks about every kind that no attempt has"},
          "goal": {**STR, "description": "the goal's id; needed when several are open"},
          "again": {"type": "boolean", "description": "measure it even if this same code was tried before, for example when the change is outside the folder"}}, ["note"], runs=True),
    tool("goal", "Read a goal", "A goal and every attempt at it, also the failed ones: look here before trying an idea. Runs nothing. `reach` is how close the best version is to the hardware's limit. `stop.stop` says whether to end, and `stop.reason` why: near_limit "
         "(only less work would help) or target (the cost a person asked for). With the reason stuck, go on with another kind of change. With list, every goal.",
         {"goal": {**STR, "description": "the goal's id; the open one when left out"}, "attempt": {"type": "integer", "minimum": 1, "description": "one attempt in full, with the text of its change"},
          "list": {"type": "boolean", "description": "true: all goals, one line each"}}),
    tool("finish_goal", "End a goal", "Times the first version and the best one side by side, checks the results again, and ends the goal. `final` is the gain to report, with its range. The folder must hold the best version. "
         "Takes as long as start_goal. When the best version isn't at the limit, give held_by, evidence and not_tried, or it is refused with what is missing: going on is better than a weak explanation.",
         {"goal": {**STR, "description": "the goal's id; the open one when left out"}, "held_by": {**STR, "description": "what holds the best version where it is, such as the cause that is left and why it can't go"},
          "evidence": {"type": "array", "items": STR, "minItems": 1, "description": "what shows it: numbers of attempts, or ids of saved records"},
          "not_tried": {"type": "object", "properties": {k: STR for k in reach.MUST}, "additionalProperties": False, "description": "for each kind of change that no attempt has, why it wasn't tried"},
          "drop": {"type": "boolean", "description": "true, only when the person wants to stop now: end it without running anything, with no final gain and the gap unexplained"}}, runs=True),
    tool("state_limit", "State a limit you counted", "Keeps one part of the least time for a goal, in your own numbers, when `reach` says that part isn't known. Runs nothing. The least time is count / rate. Count from the code and the data: rounds of a loop, bytes "
         "to read, operations. Take the rate from this hardware's documented or measured numbers (chip, instruction, close_up), never from the program's own time or from the time you hope for. A percentage is shown once arithmetic, bandwidth and latency are all known. "
         "What you state is marked as stated and doesn't end a goal by itself. If you can't count a part, leave it unknown.",
         {"goal": {**STR, "description": "the goal's id; the open one when left out"},
          "of": {"type": "string", "enum": ["now", "task"], "description": "now: the work a version does as it is. task: the least work that any program for the task needs"},
          "part": {"type": "string", "enum": list(reach.PARTS), "description": "latency is work that waits for the work before it, one after another"},
          "count": {"type": "number", "minimum": 0, "description": "how much there is to do; 0 when there is none of it"}, "unit": {**STR, "description": "of what: rounds, bytes, multiplications"},
          "rate": {"type": "number", "exclusiveMinimum": 0, "description": "how many a second the hardware does at most"},
          "count_from": {**STR, "description": "where the count comes from"}, "rate_from": {**STR, "description": "where the rate comes from"},
          "count_source": {"type": "string", "enum": list(reach.SOURCES)}, "rate_source": {"type": "string", "enum": list(reach.SOURCES)},
          "attempt": {"type": "integer", "minimum": 0, "description": "with now: which version, 0 for the first. The best one when left out"}}, ["of", "part", "count", "count_from"]),
    tool("job", "Explain a job on many devices", "Joins the recordings of one job on many GPUs, chips or processes (PyTorch's profiler, Nsight Systems' SQLite export, rocprof, XProf, this profiler's own marks): "
         "which rank holds up the others and why, exchanges split into moving data and waiting, slow links, the longest chain, and what to fix first with the most it could save. Runs nothing. It writes small summaries into a folder `parts` "
         "beside the recordings. The answer has a record's id for next_steps, and `file`, which close_up's job/job takes.",
         {"folder": {**STR, "description": "absolute path of the folder with one recording for each process or device"},
          "sizes": {"type": "array", "items": STR, "minItems": 2, "maxItems": 32, "description": "instead of folder: absolute paths of .job files of the same job at different sizes, for speedup and efficiency"}}, runs=True),
    tool("close_up", "Look closer at one bottleneck", "Shows what the hardware does with one file, closer than explain: next_steps names the view that says more about a bottleneck, in `closer`, "
         "with the arguments to use here. The answer is a page of text and `source`, which says whether it is measured, recorded, simulated or modelled: say so when you repeat a number. "
         "For more, go on at next_offset, or give part for the data behind it. Costs nothing and changes no file. Some views build the function and run one call of it here with made-up inputs, never the whole program. The views: " + closeups.menu(),
         {"view": {**STR, "enum": list(closeups.views())},
          "file": {**STR, "description": "absolute path of a source file or a saved report"},
          "name": {**STR, "description": "instead of file: an id or a recorded example, for a view that takes one"},
          "record": {**STR, "description": "instead of file: a saved answer's id, for a view that takes one"},
          "function": {**STR, "description": "which function, when the file has several"},
          "options": {"type": "object", "description": "the view's own options. " + closeups.options()},
          "part": {**STR, "description": "instead of text: one place in the view's data, such as levels/0/lines. Empty for an outline of it all"},
          "offset": {"type": "integer", "minimum": 0}, "limit": {"type": "integer", "minimum": 1, "maximum": 400}}, ["view"], runs=True),
    tool("what_if", "What a faster line would gain", "Finds by experiment how much shorter the whole run gets when a line is made faster: every other thread is held while the line runs, and the held time is taken off. Use it for a program with "
         "several threads, where the hottest line is often not the one that limits it. Each row has the line's curve of gains with ranges, its rank by gain and by time, and agrees=false where time spent misleads. next_steps uses the "
         "result by itself afterwards. Runs the program about 70 times, and up to three times as often on a busy machine. If reliable is false the machine was busy: say so. Lines of compiled code only, built with -g; a Python program is refused with the reason.",
         {"command": {"type": "array", "items": STR, "minItems": 1, "description": "the program and its arguments. No shell"}, "folder": {**STR, "description": "the absolute path of the folder to run it in"},
          "safe_to_repeat": {"type": "boolean", "description": "true: running it many times does no harm. Anything else is refused"},
          "goal": {"type": "string", "enum": ["total", "rate", "latency"], "description": "total, when left out: the whole run. rate: the time for each visit to a mark. latency: from a region's begin to its end"},
          "at": {**STR, "description": "the mark's or region's name, for rate and latency"},
          "lines": {"type": "array", "items": STR, "description": "FILE:LINE or function names to try; the hottest ones when left out"},
          "blocks": {"type": "integer", "minimum": 2, "maximum": 50, "description": "runs of each line at each speed; 5 when left out. More make the ranges narrower"}}, ["command", "folder", "safe_to_repeat"], runs=True),
    tool("sweep", "Run over threads, sizes or a setting", "Runs a program for several values of one thing and reads the curve. over=threads: how much faster more threads make it, where each thread's time went, and what stops it. over=size: how time and "
         "memory grow, and which functions grow fastest, which finds code that is quadratic by accident. over=setting: the best value, and where the curve bends. {n} in the command, or in env, stands for the value.",
         {"command": {"type": "array", "items": STR, "minItems": 1, "description": "the program and its arguments, with {n} where the value goes. No shell"}, "folder": {**STR, "description": "the absolute path of the folder to run it in"},
          "safe_to_repeat": {"type": "boolean", "description": "true: running it many times does no harm. Anything else is refused"},
          "over": {"type": "string", "enum": ["threads", "size", "setting"]}, "values": {**STR, "description": "1..8, 1000..64000 (doubling), 100..800:50 (steps of 50) or 1,2,4"},
          "env": {"type": "object", "additionalProperties": {"type": "string"}, "description": "variables to set, such as {\"OMP_NUM_THREADS\": \"{n}\"}"},
          "runs": {"type": "integer", "minimum": 2, "maximum": 50, "description": "runs of each value; 5 when left out"},
          "bytes": {"type": "integer", "minimum": 1, "description": "how many bytes one unit of the setting works on, to compare with the caches"}}, ["command", "folder", "safe_to_repeat", "over", "values"], runs=True),
    tool("forms", "Read what the compiler made", "Every form a source file takes on its way to the hardware (syntax tree, intermediate representations, assembly and so on) "
         "and what each compiler pass changed. Call it with the file alone for the names, then with a form, and a pass if you want the form as it stood then. "
         "Text comes in pages of lines; next_offset says where to go on.",
         {"file": {**STR, "description": "absolute path of the source file"},
          "on": {**STR, "description": "the kind of hardware, needed when more than one takes the file"},
          "target": {**STR, "description": "what to build for; a wrong one is answered with the list"},
          "options": {"type": "object", "additionalProperties": {"type": "string"}, "description": "the hardware's own options, such as compiler or flags; a wrong one is answered with the list"},
          "form": {**STR, "description": "a form's id, from the list"},
          "pass": {**STR, "description": "a pass of that form: its number from the list, or its name"},
          "show": {"type": "string", "enum": ["names", "text", "diff"], "description": "names: the forms, with their passes. text: the form, or the form after the pass. "
                   "diff: what the pass changed. When left out: names without a form, text with one"},
          "offset": {"type": "integer", "minimum": 0}, "limit": {"type": "integer", "minimum": 1, "maximum": 2000, "description": "lines, 300 when left out"}}, ["file"], runs=True),
]
if Path(ATLAS[1]).exists():
    ISA = {**STR, "description": "only this instruction set, by the name an answer gives it"}
    TOOLS += [
        tool("instruction", "Look up an instruction", "One instruction taken apart: its forms, encoding, what it reads and writes, what it needs, how long it takes and "
             "where each time comes from (`measured`, `documented` or `modelled`), the order software must keep, the source code that becomes it and the nearest one elsewhere. Nothing of yours is run.",
             {"what": {**STR, "description": "a mnemonic, a line of assembly, its bytes in hex, an intrinsic, or path/file.c:12 for the instructions a source line becomes"},
              "record": {**STR, "description": "instead of what: a saved record's id, or \"last\", for the instructions of its costliest lines"}, "isa": ISA}),
        tool("find_instructions", "Search instructions", "Instructions by what they do or by a property: rotate right; reads flags; latency>4; needs <extension>; width 256; kind:divide. Words can be combined.",
             {"query": STR, "isa": ISA, "limit": {"type": "integer", "minimum": 1, "maximum": 200, "description": "30 when left out"}}, ["query"]),
    ]
if Path(CHIPS[1]).exists():
    TOOLS += [
        tool("chip", "Read what a chip is made of", "Every unit of a chip with its sizes, latencies, rates and limits. Each fact has its kind (`measured`, `documented`, `modelled`, or `unknown` with the "
             "reason) and its source. Without id: the list of chips. A whole chip is long, so ask for a unit, a kind or words when you can.",
             {"id": {**STR, "description": "a chip's id from the list"}, "unit": {**STR, "description": "only this unit and what is in it"},
              "kind": {"type": "string", "enum": ["measured", "documented", "modelled", "unknown"]}, "find": {**STR, "description": "only facts with these words"}}),
        tool("ask_chip", "Measure instructions on this chip", "How long a few instructions take on this Mac's own processor, measured now several times, with the spread: cycles for one copy, on performance and "
             "efficiency cores. Sweep a memory size, or any number written {n} in the text. x1 is the memory, x2 its size less 1, x3 its size, and x0 an offset into it; the memory is a ring in random order, so "
             "`ldr x0, [x1, x0]` measures a load's latency. x4-x15 and v0-v31 hold ones; x16, x18, x29 and sp are taken. It refuses when the Mac is too busy to trust the answer: say so, don't guess. Takes seconds.",
             {"code": {**STR, "description": "ARM instructions, one a line or with ; between them"}, "setup": {**STR, "description": "instructions to run once before the loop"},
              "sweep": {**STR, "description": "n=1,2,4 or n=100..800:50 (steps of 50) or n=1..64 (doubling)"}, "size": {**STR, "description": "memory x1 points to: 64K, or a range such as 16K..64M"},
              "step": {**STR, "description": "bytes between the ring's places, or a range"}, "copies": {"type": "integer", "minimum": 1, "description": "copies in one pass; enough for 96 instructions when left out"},
              "cores": {"type": "string", "enum": ["P", "E", "PE"]},
              "anyway": {"type": "boolean", "description": "answer even on a busy Mac; the answer then says it can't be trusted"}}, ["code"], runs=True),
    ]
SUITE_TOOLS = json.loads(SUITE.read_text(encoding="utf-8"))["tools"] if SUITE.exists() else []
TOOLS += SUITE_TOOLS
KINDS = {"number": (int, float), "boolean": bool, "string": str, "integer": int, "object": dict, "array": list}


class Bad(Exception):
    """A JSON-RPC error: code, message, data."""


def check(schema, args):
    """Hold arguments to the tool's own schema. Says what is wrong so that an agent can put it right."""
    props = schema["properties"]
    for k in args:
        if k not in props:
            raise cli.Refused(f"There is no argument {k}. There are: {', '.join(props) or 'none'}.")
    for k in schema["required"]:
        if k not in args:
            raise cli.Refused(f"The argument {k} is needed.")
    for k, v in args.items():
        p = props[k]
        if not isinstance(v, KINDS[p["type"]]) or isinstance(v, bool) != (p["type"] == "boolean"):
            raise cli.Refused(f"{k} must be of type {p['type']}.")
        if "enum" in p and v not in p["enum"]:
            raise cli.Refused(f"{k} must be one of: {', '.join(p['enum'])}.")
        if p["type"] == "number" and (v < p.get("minimum", v) or v <= p.get("exclusiveMinimum", v - 1)):
            raise cli.Refused(f"{k} must be {'0 or more' if 'minimum' in p else 'above 0'}.")
        if p["type"] == "integer" and not p.get("minimum", v) <= v <= p.get("maximum", v):
            raise cli.Refused(f"{k} must be {p['minimum']} or more" + (f", and at most {p['maximum']}." if "maximum" in p else "."))


def summary(k) -> dict:
    """The answer with enough to act on, and how much more the record holds."""
    r = k["record"]
    return {"id": k["id"], "answer": r["answer"], **({"failed": r["failed"]} if r.get("failed") else {}), "main_cause": record.main_cause(r), "backend": r["backend"], "target": r["target"], "subject": r["subject"],
            "workload": r["workload"], "metric": r["metric"], "limit": r["limit"], "causes": r["causes"], "unexplained": r["unexplained"],
            "lines": sorted(r["lines"], key=lambda l: -l["share"])[:5], "advice": r["advice"], **({"memory": m} if (m := flames.memory(k)) else {}), "caveats": r["caveats"], "energy": energy.said(r["energy"]) if r.get("energy") else None,
            "in_record": {n: len(r.get(n, [])) for n in ("lines", "units", "moves", "spans", "stages", "operations", "overheads", "device_time", "counters", "series", "steps", "labels")}}


def read_part(args) -> dict:
    k, part = cli.find(args["id"]), args["part"]
    if part == "summary":
        return summary(k)
    got = k["record"].get(part, [])
    if "unit" in args:
        keys = {"units": ("id", "parent"), "moves": ("from", "to"), "spans": ("unit",)}.get(part)
        if not keys:
            raise cli.Refused("unit goes with the parts units, moves and spans.")
        got = [x for x in got if args["unit"] in [x[n] for n in keys]]
    out = {"id": k["id"], "part": part}
    if part == "causes":
        out["unexplained"] = k["record"]["unexplained"]
    if not isinstance(got, list):
        return out | {"value": got}
    at, n = args.get("offset", 0), args.get("limit", 50)
    return out | {"value": got[at:at + n], "total": len(got)} | ({"next_offset": at + n} if at + n < len(got) else {})


class Server:
    """Reads messages from `inp`, one a line, and answers on `out`."""

    def __init__(self, inp, out):
        self.inp, self.out = inp, out
        self.lock = threading.Lock()        # over `out`, `open`, `proc` and `closing`
        self.open = {}                      # id of a waiting or running call -> False once it is cancelled
        self.beside = {}                    # id of a call of the chip suite -> its process. These run beside the others, since one may wait for a long run
        self.jobs, self.proc, self.running, self.closing, self.greeted = queue.Queue(), None, None, False, False

    def send(self, msg):
        with contextlib.suppress(OSError, ValueError):      # the client has gone
            self.out.write(json.dumps(msg) + "\n")
            self.out.flush()

    def reply(self, mid, modern, result):
        if modern:
            result = {"resultType": "complete", **result, "_meta": {META + "serverInfo": SERVER}}
        with self.lock:
            if self.open.pop(mid, True):    # nothing more may be said about a cancelled one
                self.send({"jsonrpc": "2.0", "id": mid, "result": result})

    def fail(self, mid, code, message, data=None):
        with self.lock:
            self.send({"jsonrpc": "2.0", **({} if mid is None else {"id": mid}), "error": {"code": code, "message": message, **({"data": data} if data else {})}})

    def serve(self):
        worker = threading.Thread(target=self.work, daemon=True)
        worker.start()
        try:
            for line in self.inp:
                if line.strip():
                    self.line(line)
        finally:
            with self.lock:
                self.closing = True
                self.open = dict.fromkeys(self.open, False)
                beside = list(self.beside.values())
            self.jobs.put(None)
            for proc in beside:
                with contextlib.suppress(OSError):
                    proc.terminate()
            self.kill()
            worker.join(5)

    def line(self, line):
        try:
            msg = json.loads(line)
        except ValueError:
            return self.fail(None, -32700, "That line is not JSON.")
        mid = msg.get("id") if isinstance(msg, dict) else None
        good = isinstance(msg, dict) and msg.get("jsonrpc") == "2.0" and isinstance(msg.get("method"), str)
        if not good or "id" in msg and (isinstance(mid, bool) or not isinstance(mid, (str, int))):
            if isinstance(msg, dict) and "method" not in msg and ("result" in msg or "error" in msg):
                return None     # an answer to a question this server never asks
            return self.fail(mid if isinstance(mid, (str, int)) and not isinstance(mid, bool) else None, -32600, "That is not a JSON-RPC 2.0 request.")
        params = msg.get("params", {})
        if "id" not in msg:
            if msg["method"] == "notifications/cancelled" and isinstance(params, dict):
                self.cancel(params.get("requestId"))
            return None
        try:
            if not isinstance(params, dict):
                raise Bad(-32602, "params must be an object.")
            self.request(mid, msg["method"], params)
        except Bad as err:
            self.fail(mid, *err.args)
        except Exception as err:  # noqa: BLE001 - one bad request must not end the server
            self.fail(mid, -32603, f"{type(err).__name__}: {err}")
        return None

    def request(self, mid, method, params):
        meta = params.get("_meta") if isinstance(params.get("_meta"), dict) else {}
        version = meta.get(META + "protocolVersion")
        modern = version is not None
        if modern and version not in MODERN:
            raise Bad(-32022, "Unsupported protocol version", {"supported": list(MODERN), "requested": version})
        if modern and not isinstance(meta.get(META + "clientCapabilities"), dict):
            raise Bad(-32602, f"_meta needs {META}clientCapabilities.")
        if method == "initialize" and not modern:
            self.greeted = True
            asked = params.get("protocolVersion")
            return self.reply(mid, False, {"protocolVersion": asked if asked in LEGACY else LEGACY[0], "capabilities": {"tools": {}}, "serverInfo": SERVER,
                                           "instructions": HELP})
        if method == "ping":
            return self.reply(mid, modern, {})
        if not modern and not self.greeted:
            raise Bad(-32602, f"Begin with initialize ({', '.join(LEGACY)}), or give {META}protocolVersion in _meta ({', '.join(MODERN)}).")
        cached = {"ttlMs": 3600000, "cacheScope": "public"} if modern else {}
        if method == "server/discover" and modern:
            return self.reply(mid, True, {"supportedVersions": list(MODERN), "capabilities": {"tools": {}}, "instructions": HELP, **cached})
        if method == "tools/list":
            return self.reply(mid, modern, {"tools": TOOLS, **cached})
        if method != "tools/call":
            raise Bad(-32601, f"There is no method {method}.")
        name, args = params.get("name"), params.get("arguments", {})
        spec = next((t for t in TOOLS if t["name"] == name), None)
        if not spec:
            raise Bad(-32602, f"Unknown tool: {name}")
        if not isinstance(args, dict):
            raise Bad(-32602, "arguments must be an object.")
        with self.lock:
            if mid in self.open:
                raise Bad(-32600, "That id is still in use.")
            self.open[mid] = True
        if name in ("what_if", "sweep", "start_goal", "try_change", "finish_goal", "explain", "hardware", "forms", "close_up", "instruction", "find_instructions", "chip", "ask_chip"):
            self.jobs.put((mid, modern, spec, args))
        elif spec in SUITE_TOOLS:
            threading.Thread(target=self.call, args=(mid, modern, spec, args), daemon=True).start()
        else:
            self.call(mid, modern, spec, args)
        return None

    def call(self, mid, modern, spec, args):
        """Run one tool. What goes wrong is the tool's result, so that the agent sees it and can put it right."""
        try:
            check(spec["inputSchema"], args)
            got, bad = json.dumps(self.suite(mid, spec["name"], args) if spec in SUITE_TOOLS else getattr(self, "do_" + spec["name"])(args), ensure_ascii=False, separators=(",", ":")), False
        except cli.Refused as err:
            got, bad = cli.pasteable(str(err)), True
        except Exception as err:  # noqa: BLE001
            got, bad = f"The tool failed: {type(err).__name__}: {err}", True
        self.reply(mid, modern, {"content": [{"type": "text", "text": got}], "isError": bad})

    def work(self):
        while (job := self.jobs.get()) is not None:
            with self.lock:
                go = self.open.get(job[0])
                self.running = job[0]
                if not go:
                    self.open.pop(job[0], None)
            if go:
                self.call(*job)
            self.running = None

    def cancel(self, mid):
        with self.lock:
            if isinstance(mid, bool) or not isinstance(mid, (str, int)) or mid not in self.open:
                return
            self.open[mid] = False
            mine, beside = self.running == mid, self.beside.get(mid)
        if mine:
            self.kill()
        elif beside:                        # run_stage then stops what it started; stage_job only stops waiting
            with contextlib.suppress(OSError):
                beside.terminate()

    def kill(self):
        """Stop the running explanation and all it started: ask first, then insist."""
        with self.lock:
            proc = self.proc
        if proc:
            for sig, wait in ((signal.SIGTERM, 2), (signal.SIGKILL, 1)):
                with contextlib.suppress(OSError):
                    os.killpg(proc.pid, sig)
                with contextlib.suppress(subprocess.TimeoutExpired):
                    proc.wait(wait)

    def suite(self, mid, name, args):
        """One tool of the chip design suite, in a process of its own. A stage left running ends when this server does."""
        with self.lock:
            if self.closing or not self.open.get(mid):
                raise cli.Refused("Stopped.")
            proc = self.beside[mid] = subprocess.Popen([sys.executable, str(SUITE.parents[2] / "explorer.py"), "chip", "agent", name, "-"], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                                       text=True, encoding="utf-8", errors="replace", start_new_session=True, env={**os.environ, "CHIP_JOB_UNTIL": str(os.getpid())})
        try:
            out, err = proc.communicate(json.dumps(args))
        finally:
            with self.lock:
                self.beside.pop(mid, None)
        try:
            got = json.loads(out)
        except ValueError:
            raise cli.Refused(" ".join(err[-2000:].split()) or f"It ended with code {proc.returncode} and said nothing.") from None
        if proc.returncode:
            raise cli.Refused(got["error"])
        return got

    def run(self, argv, *, folder=None, program=None, data=True, fine=(0,)):
        with self.lock:
            if self.closing or self.open.get(self.running) is False:
                raise cli.Refused("Stopped.")
            self.proc = subprocess.Popen((program or RUN) + argv, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8",
                                         errors="replace", start_new_session=True, cwd=folder)
        out, err = self.proc.communicate()
        code, self.proc = self.proc.returncode, None
        if code not in fine or code and not out.strip():
            raise cli.Refused(" ".join((err[-4000:] or out[-1000:]).split()) or f"It ended with code {code} and said nothing.")
        return json.loads(out) if data else out

    def do_hardware(self, a):
        if a.get("name"):
            return self.run(["hardware", "--json", "--", str(a["name"])])
        return {"hardware": self.run(["hardware", "--json"])}

    def do_job(self, args):
        if ("folder" in args) == ("sizes" in args):
            raise cli.Refused("Give either folder or sizes.")
        for p in args.get("sizes", [args.get("folder")]):
            if not Path(p).is_absolute() or not Path(p).exists():
                raise cli.Refused(f"There is no {p}. Give an absolute path.")
        return self.run(["scale", *args["sizes"], "--json"] if "sizes" in args else ["--json", "--", args["folder"]], program=JOB)

    @staticmethod
    def settings(args) -> list:
        out = []
        for k, v in args.get("inputs", {}).items():
            if not isinstance(v, (int, float, str)) or "=" in k:
                raise cli.Refused(f"inputs: {k} must be a number, a word, true or false.")
            out.append(f"--set={k}={str(v).lower() if isinstance(v, bool) else v}")
        return out

    def do_explain(self, args):
        argv = ["why", "--kept"]
        for k in ("on", "target", "threads", "flags"):
            if k in args:
                argv.append(f"--{k}={args[k]}")
        argv += self.settings(args)
        if ("file" in args) == ("command" in args):
            raise cli.Refused("Give one of file, command or pid.")
        if args.get("once") and "command" not in args:
            raise cli.Refused("once goes with command.")
        if ("window" in args or args.get("stop_after")) and ("command" not in args or "window" not in args):
            raise cli.Refused("window goes with command, and stop_after with window.")
        if "pid" in args:
            if set(args) - {"pid", "seconds", "on"}:
                raise cli.Refused("With pid, give only seconds and on.")
            return summary(self.run(argv + [f"--pid={args['pid']}"] + ([f"--for={args['seconds']:g}"] if "seconds" in args else [])))
        if "seconds" in args:
            raise cli.Refused("seconds goes with pid.")
        if "command" in args:
            if not all(isinstance(x, str) for x in args["command"]) or {"inputs", "function", "flags"} & set(args):
                raise cli.Refused("With command, give words only in command, and no inputs, function or flags.")
            if not Path(args.get("folder", "")).is_absolute() or not Path(args["folder"]).is_dir():
                raise cli.Refused("With command, give folder: the absolute path of the folder to run it in.")
            if "window" in args:
                argv.append("--window={:g}:{:g}".format(*args["window"]))
                argv += ["--stop-after"] * bool(args.get("stop_after"))
            return summary(self.run(argv + ["--once"] * bool(args.get("once")) + ["--run", *args["command"]], folder=args["folder"]))
        if not Path(args["file"]).is_file():
            raise cli.Refused(f"There is no file {Path(args['file']).absolute()}. Give its absolute path.")
        if by := cli.RUN_BY.get(Path(args["file"]).suffix.lower()):            # never started twice before the agent has said that it may be
            raise cli.Refused(f"{Path(args['file']).name} is explained as a whole program. Give command instead of file: {json.dumps([by, args['file']])}, with folder, and once=true if it sends, writes, deletes or charges for anything.")
        return summary(self.run(argv + ["--", args["file"] + (f":{args['function']}" if args.get("function") else "")]))

    def atlas(self, argv, args):
        return self.run(["--json", "--short", *([f"--isa={args['isa']}"] if "isa" in args else []), *argv], program=ATLAS)

    def do_instruction(self, args):
        if ("what" in args) == ("record" in args):
            raise cli.Refused("Give either what or record.")
        return self.atlas([f"--record={args['record']}"] if "record" in args else ["--", args["what"]], args)

    def do_find_instructions(self, args):
        return self.atlas(["--find", f"--limit={args.get('limit', 30)}", "--", args["query"]], args)

    def do_chip(self, args):
        if "id" not in args:
            if args:
                raise cli.Refused("Give an id with unit, kind or find.")
            return self.run(["chips", "--json"], program=CHIPS)
        return self.run(["chips", "--json", *(f"--{k}={args[k]}" for k in ("unit", "kind", "find") if k in args), "--", args["id"]], program=CHIPS)

    def do_ask_chip(self, args):
        return self.run(["ask", "--json", *(f"--{k}={args[k]}" for k in ("setup", "sweep", "size", "step", "copies", "cores") if k in args), *(["--anyway"] if args.get("anyway") else []), "--", args["code"]], program=CHIPS)

    def do_next_steps(self, args):
        k = cli.find(args["id"])
        r = k["record"]
        todo = attempts.plan(k, by=args.get("by", "time"))
        return {"id": k["id"], "command": k["request"].get("command"), **todo, "limits": todo["limits"] or "not known", "caveats": r["caveats"]}

    def do_query(self, args):
        if ("id" in args) == ("timeline" in args):
            raise cli.Refused("Give either id or timeline.")
        if "timeline" in args and not Path(args["timeline"]).is_absolute():
            raise cli.Refused("Give timeline as an absolute path.")
        return self.run(["query", "--json", *(f"--{k}={args[k]}" for k in ("id", "timeline", "limit") if k in args), *(["--", args["sql"]] if args.get("sql") else [])])

    def do_flame(self, args):
        got = flames.answer(cli.find(args["id"]), args.get("width"), args.get("by", "path"), args.get("find", ""), args.get("at"), args.get("limit", 10), cli.find(args["against"]) if "against" in args else None,
                            *(self.words(args, x) if args.get(x) else () for x in ("fold", "hide")))
        got.pop("difference", None)
        return got

    def do_start_goal(self, args):
        if ("file" in args) == ("command" in args):
            raise cli.Refused("Give either file, with function, or command.")
        argv = ["optimize", "--brief", *(f"--{k}={args[k]}" for k in ("on", "target", "threads", "runs", "note", "flags", "by", "until") if k in args)]
        argv += [f"--{k}={shlex.join(self.words(args, k))}" for k in ("check", "build") if k in args]
        argv += ["--same-output"] * bool(args.get("same_output")) + ([f"--expect={args['expected_file']}"] if "expected_file" in args else [])
        argv += ["--memory"] * (args.get("aim") == "memory")
        folder = args.get("folder")
        if folder is not None and not (Path(folder).is_absolute() and Path(folder).is_dir()):
            raise cli.Refused("folder must be the absolute path of a folder that exists.")
        argv += [f"--folder={folder}"] if folder else []
        if "command" in args:
            if not {"folder", "safe_to_repeat"} <= set(args) or {"function", "inputs", "threads", "flags"} & set(args):
                raise cli.Refused("With command, give folder and safe_to_repeat as well, and no function, inputs, threads or flags. Its build command has its flags.")
            return self.run([*argv, "--repeat" if args["safe_to_repeat"] else "--once", "--run", *self.words(args, "command")], folder=folder)
        if not Path(args["file"]).is_file():
            raise cli.Refused(f"There is no file {Path(args['file']).absolute()}. Give its absolute path.")
        return self.run([*argv, *["--repeat"] * bool(args.get("safe_to_repeat")), *self.settings(args), "--", args["file"] + (f":{args['function']}" if args.get("function") else "")])

    @staticmethod
    def words(args, name):
        if not args[name] or not all(isinstance(x, str) for x in args[name]):
            raise cli.Refused(f"{name} must be a list of words, such as [\"make\", \"test\"].")
        return args[name]

    def do_try_change(self, args):
        return self.run(["try", "--brief", *(f"--{k}={args[k]}" for k in ("goal", "cause", "kind") if k in args), *["--again"] * bool(args.get("again")), "--", args["note"]])

    def do_goal(self, args):
        if args.get("list"):
            return {"goals": [{"id": g["id"], "status": g["status"], "program": attempts.title(g), "note": g["note"], "attempts": len(g["attempts"]), "best": g["best"]} for g in attempts.goals()[:50]]}
        g = attempts.find(args.get("goal"))
        if "attempt" in args:
            if args["attempt"] > len(g["attempts"]):
                raise cli.Refused(f"There is no attempt {args['attempt']}. The goal has {len(g['attempts'])}.")
            return g["attempts"][args["attempt"] - 1]
        return attempts.brief(attempts.view(g))

    def do_finish_goal(self, args):
        said = [*([f"--held-by={args['held_by']}"] if "held_by" in args else []), *(f"--evidence={x}" for x in args.get("evidence", [])), *(f"--not-tried={k}={w}" for k, w in args.get("not_tried", {}).items())]
        return self.run(["finish", "--brief", *["--drop"] * bool(args.get("drop")), *said, *(["--", args["goal"]] if "goal" in args else [])])

    def do_state_limit(self, args):
        g = attempts.limit(attempts.find(args.get("goal")), args["of"], args["part"], args["count"], args.get("unit"), args.get("rate"), args["count_from"], args.get("rate_from"), args.get("count_source", "counted"), args.get("rate_source"), args.get("attempt"))
        return attempts.brief(attempts.view(g))

    def experiment(self, argv, args):
        if not args["safe_to_repeat"]:
            raise cli.Refused("This runs the program many times. Nothing was run, because safe_to_repeat is false.")
        if not Path(args["folder"]).is_absolute() or not Path(args["folder"]).is_dir():
            raise cli.Refused("folder must be the absolute path of a folder that exists.")
        k = self.run([*argv, "--repeat", "--json", "--run", *self.words(args, "command")], folder=args["folder"], program=GAINS)
        return {"id": k["id"], "kind": k["kind"], "command": k["request"]["command"], **k["result"]}

    def do_what_if(self, args):
        return self.experiment(["causal", *(f"--{k}={args[k]}" for k in ("goal", "at", "blocks") if k in args), *(f"--line={x}" for x in (self.words(args, "lines") if args.get("lines") else []))], args)

    def do_sweep(self, args):
        env = args.get("env", {})
        if not all(isinstance(v, str) for v in env.values()):
            raise cli.Refused("env: each variable needs a text value, such as \"{n}\".")
        head = ["sweep", f"n={args['values']}"] if args["over"] == "setting" else ["scaling", f"--{args['over']}={args['values']}"]
        return self.experiment([*head, *(f"--env={k}={v}" for k, v in env.items()), *(f"--{k}={args[k]}" for k in ("runs", "bytes") if k in args)], args)

    def do_forms(self, args):
        if not Path(args["file"]).is_file():
            raise cli.Refused(f"There is no file {Path(args['file']).absolute()}. Give its absolute path.")
        show = args.get("show") or ("text" if "form" in args or "pass" in args else "names")
        argv = ["lower", "--json", *(f"--{k}={args[k]}" for k in ("on", "target") if k in args)]
        for k, v in args.get("options", {}).items():
            if not k.replace("-", "").replace("_", "").isalnum() or not isinstance(v, str):
                raise cli.Refused(f"options: {k} must be a name with a text value.")
            if k in ("on", "target", "form", "pass", "lines", "list", "diff", "json", "help"):
                raise cli.Refused(f"{k} is not one of the hardware's own options.")
            argv.append(f"--{k}={v}")
        if show == "names":
            return self.run([*argv, "--list", "--", args["file"]], program=FORMS)
        at, n = args.get("offset", 0), args.get("limit", 300)
        argv += [f"--{k}={args[k]}" for k in ("form", "pass") if k in args] + ["--diff"] * (show == "diff") + [f"--lines={at + 1}:{at + n}"]
        got = self.run([*argv, "--", args["file"]], program=FORMS)
        return got | ({"next_offset": at + n} if at + n < got["total_lines"] else {})

    def do_close_up(self, args):
        try:
            words = closeups.argv(args["view"], args, "part" in args)
            got = self.run(words[1:], program=[sys.executable, words[0]], data="part" in args)
            at = args.get("offset", 0)
            shown = closeups.part(got, args["part"], at, args.get("limit", 50)) if "part" in args else closeups.page(got, at, args.get("limit", 80))
        except ValueError as err:
            raise cli.Refused(str(err)) from err
        return {"view": args["view"], "source": closeups.views()[args["view"]]["source"], **shown}

    def do_read_record(self, args):
        return read_part(args)

    def do_look(self, args):
        k = cli.find(args["id"])
        mod = cli.backends.load(k["record"]["backend"])
        if not hasattr(mod, "look"):
            raise cli.Refused(f"{mod.TITLE} doesn't keep single cycles.")
        try:
            return mod.look(k["record"], args)
        except (LookupError, ValueError) as err:
            raise cli.Refused(str(err)) from err

    def do_compare(self, args):
        return cli.compare(cli.find(args["a"]), cli.find(args["b"]))

    def do_history(self, args):
        q = {k: args[k] for k in ("program", "version", "function") if k in args}
        for k in ("since", "until"):
            if k in args:
                try:
                    q[k] = commands.moment(args[k])
                except commands.argparse.ArgumentTypeError as err:
                    raise cli.Refused(str(err)) from None
        return {"records": cli.history_rows(args.get("file"), args.get("limit", 20), **q)}

    # --- over time (perf/always) ---

    @staticmethod
    def place(args) -> str:
        if not Path(args["folder"]).is_absolute() or not Path(args["folder"]).is_dir():
            raise cli.Refused("Give folder: the absolute path of the folder to run it in.")
        return args["folder"]

    @staticmethod
    def labels(args) -> list:
        return [f"--label={k}={v}" for k, v in args.get("label", {}).items()]

    def do_recorded(self, args):
        what = args["what"]
        q = [f"--{k}={args[k]}" for k in ("program", "version", "since", "until") if k in args] + self.labels(args)
        if what == "change":
            if "a" not in args or "b" not in args or "function" in args:
                raise cli.Refused("For change give a and b, and no function.")
            return self.run(["compare", "--brief", *q, "--", args["a"], args["b"]])
        if "a" in args or "b" in args:
            raise cli.Refused("a and b go with what: change.")
        return self.run(["history", "--json", "--runs" if what == "versions" else "--top", "-n", str(args.get("limit", 20)), *([f"--function={args['function']}"] if "function" in args else []), *q])

    def do_record_program(self, args):
        said = self.run(["record", "--kept", *([f"--version={args['version']}"] if "version" in args else []), *self.labels(args), "--run", *args["command"]], folder=self.place(args), data=False, fine=range(256))
        return json.loads(said.splitlines()[-1])

    def bench(self, verb, args, *more):
        if not args["safe_to_repeat"]:
            raise cli.Refused("It runs the command many times, so it is refused for one that isn't safe to repeat.")
        return self.run([verb, "--brief", *more, *([f"--build={args['build']}"] if "build" in args else []), *([f"--by={args['by']}"] if "by" in args else []), "--run", *args["command"]], folder=self.place(args), fine=(0, 3, 4))

    def do_guard(self, args):
        return self.bench("guard", args, f"--against={args['against']}", *(f"--{k}={args[k]:g}" for k in ("limit", "minutes") if k in args))

    def do_find_slower_commit(self, args):
        return self.bench("bisect", args, f"--good={args['good']}", *([f"--bad={args['bad']}"] if "bad" in args else []))


def main():
    """Keep the real stdin and stdout for messages. Anything else that prints goes to stderr, where the protocol allows it."""
    inp, out = os.fdopen(os.dup(0), encoding="utf-8", errors="replace"), os.fdopen(os.dup(1), "w", encoding="utf-8")
    os.dup2(os.open(os.devnull, os.O_RDONLY), 0)
    os.dup2(2, 1)
    attempts.AGENT = True

    def stop(*_):
        raise SystemExit(0)
    signal.signal(signal.SIGTERM, stop)
    with contextlib.suppress(KeyboardInterrupt):
        Server(inp, out).serve()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
