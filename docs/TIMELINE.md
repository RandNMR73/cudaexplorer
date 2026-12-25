# The timeline page

    python3 explorer.py timeline FILE            # open a timeline on the page
    python3 explorer.py timeline last            # the newest saved answer, or any id from `history`
    python3 explorer.py timeline FILE --text     # the same as text; --json for data, times in ns

The page is at `/timeline/`, behind **Timeline** in every explorer's bar. Each row is one SM, core or thread from the start of the run to its end.
Solid is work, striped is waiting, a thin line is time between stages. A row with several warps or workers at once has a lane for each; click its name to open it.

## What it opens

- Helion's timeline, Intra-Kernel Profiler's trace (choose its `_summary.json` with it), Megakernels' `.mkprof` 1.2, PyTorch's profiler, Nsight Systems' SQLite export and any other Chrome trace: see [PERF_TRACE.md](PERF_TRACE.md).
- Any saved answer of `why` that kept its times, on any hardware. A CUDA kernel with `__mark__("name");` before each stage keeps every stage of one warp in each block.

A file is read on this computer and sent nowhere.

## What it says

| | From |
| --- | --- |
| Each stage's time, waiting and longest piece | the file |
| **What ended a wait**: the last work another worker finished during it | worked out from the times. Some formats can record who released whom (a Chrome trace's flow events do); only PyTorch's traces and Nsight Systems' exports are read that way here |
| **What the others waited for**: the pieces of work that ended the most waiting | the same guess, added up over every wait |
| **Others waited for it**, for each stage: how much of the run the others stood still for it. After a barrier the file has the wait in the next stage; here it counts for the one that caused it | the same guess, over every wait |
| **What set the run's length**: from the last to finish back in time, going on at each wait to the work that ended it. It covers the run once, with no hole | the same guess |
| What a stage twice as fast would save | modelled, by replaying the run |

The last five are left out, with the reason, when the SMs' clocks can't be compared (`.mkprof`) or when not every worker is known to be in the file.
PyTorch's traces link each call to the work it started, so there the chain follows those links, and it is shown although other threads may be missing.
With the times alone, a worker that finished by chance just before a wait ended can't be told from the one that ended it.

Above 400,000 pieces only the longest are drawn, and the page says so. The numbers use all of them.

## Keys

Drag across to zoom, W and S to zoom, A and D to move, 0 for the whole run, C for what set its length, `[` and `]` for the piece before and after, Enter to zoom to it.

## The parts

`timeline/timeline_view.py` turns a run into what is drawn, `timeline_api.py` has the page's calls and `cli.py` the command. The reasoning is
`perf/backends/trace/trace_stages.py`'s, so `why` and this page can't disagree. A backend gets the page by filling `spans` in its record, and
`timeline` when its units share a clock and are all there ([FORMAT.md](../perf/FORMAT.md)).

    python3 timeline/tests/test_timeline.py
