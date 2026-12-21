# The edit loop: where a person's and an agent's wait goes

This note explains where KernelScope's CPU side spends the time between an action in the studio (an edit, a
Build, a new kernel, a list of kernels) and its result, and which designs in the serve exist because of those
measurements. The GPU side, KernelBox's run path and Modal's containers, appears here only as the one number the
serve sees. Paths under `serve/`, `inline_sass/` and `ktime/` are in `studio/kernelscope/src/lineinfo_split/`,
paths under `webui/` in `studio/kernelscope/`, paths under `sassedit/` in
`studio/kerneltools/python/kerneltools/`, and paths under `stall/` in `sass-isa/tools/stall/`.

Words used below. A **memo hit** is a build whose inputs were built before, so the serve replays the stored
result. The **reference twin** (`<kernel>__ref`) is the source with each `__sass__` block replaced by its `else`
body, which every build of a kernel with blocks also makes. A build answers in two steps: **phase A** replies with
real machine code as soon as it compiles, and the **upgrade** (phase B) proves that the split build is
byte-identical and saves the version. The **oracle gate** lists a patched cubin with `nvdisasm` to check its
bytes. Each kernel's ops run in a **kernel worker**, a process forked from the serve's warm **zygote**.

## 1. How to measure it

`studio/kernelscope/scripts/bench_edit_to_result.py` drives the real page in headless Chromium and splits each
sample by the timing fields the serve writes into its replies (`timings.rollup`, `timings.host`,
`phase_a_stages`, and an inline SASS patch's `timings_ms` and `serve_ms`). "Loop end" below is the page's own
`kscope:loop` event. Unless a section says otherwise, the numbers come from a scratch serve over a copy of a
busy store (435 kernels, 32 GB of data, a 317 MB `store.sqlite`) on a 128-thread x86-64 Linux box under heavy
load from other work (a one-minute load of 78 to 123), and the large-kernel numbers from a 24-thread AMD Ryzen 9
5900X Linux box at a load of 13 to 50. Each cell is a median of 3 to 10 samples. Absolute times move with the
load, so read them as sizes and compare only the before and after of one section.

Four traps cost real time when these numbers were taken.

- **A sampling profiler inside the process leans.** A profiler that runs as a thread and reads
  `sys._current_frames()` sees the profiled thread only when it lets go of the GIL, in a call such as `os.stat` or
  at CPython's 5 ms switch interval. Its shares lean toward code that makes many such calls. Before acting on
  one, time the suspect function with `time.perf_counter` and `time.thread_time` on its own thread, or use an
  out-of-process sampler such as py-spy (which in turn slows in-process work more than forked children).
- **A spike that moves between spans is someone else's work.** A span measures wall time, so a concurrent task
  holding the GIL inflates whichever span is open. A once-per-restart spike of 6 to 8 s that showed as `parse`
  one time and as instrument the next was a background prewarm loading the scheduler. When one cost lands in a
  different span each time, look for same-process work started near a fixed trigger, and gate it on a quiet
  worker.
- **Two serves in an A/B must be alike.** Restart both so the processes have the same age (an hour-older serve
  ran one phase at 110 ms against 30 ms on the same code), reset each kernel with `POST /api/recompile`, and check
  `counters.nvdisasm_runs` per edit. Use edit values neither serve has seen, because a store that already holds
  the bytes answers the oracle gate itself. Across two Python builds, give each interpreter its own
  `PYTHONPYCACHEPREFIX`: 3.12.3 and 3.12.13 share `cpython-312` `.pyc` files, the native walks' guards then refuse
  both libraries, and a 12 to 18 % gap read as 1.8x.
- **A harness must live where a kernel worker lives.** A worker resides in the kernel's products directory
  (`product_cache.owner_directory`, `<kernel>/.products`), and its memos last from patch to patch only there. A
  harness in the kernel's own directory kept every memo for one patch, and its absolute times were too high.

## 2. An inline SASS edit on a small kernel

Only the text inside a `__sass__` block changes. Edit to loop end took **2,500 ms** (2,310 to 3,015), measured
with the idle delay at 1 s. The default is now 0.5 s, and an edit inside a `__sass__` block waits 0.2 s (section 14).

| stage | ms | where |
|---|---|---|
| the page's idle delay before it builds | 1,015 | `webui/liveedit.js` |
| build request, a memo hit (the marked build is unchanged) | 140 | of which `persist` 41 |
| inline SASS patch request | 700 | `serve/inline_sass_ops.py` |
| ... assembling and scheduling the patched kernel | 355 to 380 | `sassedit/redump.py` |
| ... the oracle gate's `nvdisasm`, only when the patched bytes are new | 400 to 470 more | `sassedit/apply.py` |
| ... `verdict`, `mode_diff`, `version_snapshot` | 60, 55, 40 | |
| page work between the patch reply and the next request | 300 to 500 | not split |
| follow-up reads (`runs`, `latency_recompute`, `ref_set`, `bench_ledger`) | 150 | serial, after the patch |
| an armed run (`sassrun`), sent after the patch reply | 180 | `rollup.mcp` 58, `h5` 55, `gpu` 27, `verdict` 27 |

A person's edit is new bytes nearly every time, so their patch request is about 1,100 to 1,200 ms. Section 13
explains why the gate never skips its pass, which also serves the version snapshot. The bench
swaps between two lines, so from its third sample on its bytes were already in `nvdisasm`'s listing store.

The oracle gate runs on its own thread while the redump and the partner mode's report-only fill run
(`sassedit.while-gate`), so `oracle-gate-join` shows only what is left of it. The apply's timings also split the
gate's thread (`oracle-gate` and `oracle-gate.<step>`, `sassedit/apply.py`), so a long join tells busy
`nvdisasm` slots or a pass another call started first from a slow listing. That listing cannot be warmed through
the `nvdisasm` fork server, because `nvdisasm` reads the whole cubin in its first milliseconds and does all its
work after that ([core/native/nvdisasm_forkserver/README.md](../../core/native/nvdisasm_forkserver/README.md),
"Why a whole-cubin listing cannot be warmed here").

**Why the page still waits for the gate.** The serve can answer before the gate (`verify: "deferred"`, the
default without a run in `serve/inline_sass_ops.py`), but the page sends `verify: "inline"`, or `"parallel"`
during an op (`webui/liveinline.js`). A deferred patch's reply carries no version id, so it gets no undo step and
no History event, and a person's work history matters more than about 300 ms. Freezing the version only after
its check is not a small reorder either, because the panes' rows come from the version snapshot's analysis and a
rebuild in between would join the patched bytes to the new build's artifact.

## 3. A CUDA edit and the precompiled header

| | with a `__sass__` block | without |
|---|---|---|
| edit to loop end | 4,320 ms | 2,900 ms |
| build request (phase A) | 1,570 | 1,550 |
| ... libclang `parse` | 1,030 | 1,020 |
| ... `nvcc` (cicc 400, preprocess 130 to 160, ptxas 40), overlapped with the parse | 590 to 640 | |
| upgrade request | 240 | 150 |
| inline SASS patch (as above, plus 160 to 200 queued behind the upgrade) | 870 | none |

The parse itself takes 35 to 55 ms. In 17 of 20 builds it took 820 to 1,250 ms because the toolkit's precompiled
header was rebuilt inside the build: the header directory keeps the 8 most recently used files
(`LINEINFO_SPLIT_PCH_KEEP`, `clang_setup.py`), and other processes of the same account sharing it evicted all 8
within 90 seconds. So a long-lived serve should get its own directory with `LINEINFO_SPLIT_PCH_DIR`. With 32
CUDA edits a side, the shared directory gave 12 parses of 660 to 890 ms and a private one none (29 to 45 ms); the
build request's median went from 528 to 438 ms without a block and from 928 to 563 ms with one.

`nvcc` itself, about 600 ms of a CUDA build, stays `nvcc` for every byte a build keeps.

## 4. A large kernel whose block is written on one line

An 884-row sm_103a kernel with one `__sass__` block rebuilt in full on every edit inside the block, with 4 to 16
`nvcc` runs, for two reasons that the code now handles.

- **The reference twin changed with the SASS text.** The twin kept the `else` body at its columns, and a block
  written on one line holds its SASS text before the `else` on that line, so every SASS edit moved the `else`
  body and rebuilt the twin (4 to 8 `nvcc` runs, 4 to 14 s). Now a head line that holds the block's own text is
  cut to one space (`inline_sass/rewrite.py:_blank_head`), so the twin keeps its lines and a SASS edit leaves it
  unchanged. The usual `} else {` line keeps its columns, so no shipped source's twin changed.
- **The parse never reused its cached unit.** The parse cache keeps a unit only while the names in the source's
  directory stay the same, and the serve writes several there at every build: each patch's
  `<kernel>.p<N>.cubin`, `build_memo_deps/`, the `.nvcc_out_*` scratch directory and the `proofroot-*` link. The
  fingerprint now leaves those out (`clang_setup.py:_serve_name`, `_SCRATCH_RE`), each name taken from its
  writer's constant where one exists. It still walks `build_memo_deps/` and leaves out only the memo's own
  records there, so a header a preamble probes there with `__has_include` still counts.

With both, an MCP `propose_version` of an edit inside the block went from 8,110 to 3,741 ms at a light load, with
0 `nvcc` runs where it had 4 to 11, and the page's twin pin beside the patch from 4,423 ms (4 `nvcc`) to 631 ms
(none). For a CUDA edit of the same kernel the parse went from about 1,000 ms every time to 368 ms after the
first, and phase A from 4,385 to 2,851 ms. Every version was proven byte-identical to `nvcc`'s own compile on
both sides.

One cause is left as it was. A build whose split search left statements whole publishes the coarse split and
starts a background refine (`serve/split_refine.py`); the next build stops it and compiles, so an edit inside a
block made before the split is exact still costs phase A and B in full. A replay of that edit was tried and taken
back, because an edit made while the refine ran stopped it for good and the twin never proved its finer split.

## 5. Scheduling a large kernel's patch

On the same kernel, with new bytes, a warm patch took about 4.7 s, and assembling and scheduling was most of it.
The scheduler walked the whole kernel again and again: one patch fills the pending rows three times (the
additive attempt, the accept rule's seamed fill and the reference attempt), each fill runs `predict_kernel` and
gate walks over every row, and the junction settle walks the kernel twice more. Per patch, `verify_kernel` ran 8
times and `predict_kernel` 11 to 13 times, some with exactly the inputs of an earlier call, and the floor chain
answered about 24,700 lookups. Four designs cut that, each byte-identical (the cubin's sha256, the schedule
verdict and the schedule report were compared on every patch).

**Memos for the share scope.** `verify_kernel`'s floor answers are kept for the whole share scope rather than one
walk (`stall/verify_schedule.py:_scope_floors`, keyed by the chain's map revisions, the silicon rules and the
timing law), and `hazard_surface` keeps a kernel's `verify_kernel` records so the same words walk once
(`sass_sched/surface.py:_verify_records`). The junction settle went from 822 to 263 ms and the patch from 5,980
to 5,035 ms. `verify_kernel` itself is untouched, because the stallwalk crate's `REF_SHA` stamps its syntax tree
and any edit turns the native walk off until the crate is stamped again.

**Forked fills.** From 600 rows (`sassedit/sched.py:ACCEPT_BESIDE_MIN_ROWS`,
`inline_sass/mode_diff.py:BESIDE_MIN_ROWS`) the seamed fill, the reference attempt (`sched._FillBeside`) and the
mode diff's partner fill (`mode_diff.BesideFills`) run in forked children beside the additive attempt; other
speculative fills fork from 2,000 rows (`SPEC_MIN_ROWS`), and `KBOX_SCHED_SPECULATE=0` forks none. A child's
answer is taken only for the very same call under the same verifier identity (the scheduler's code, its silicon
rules and its bundle), and nothing forks while that identity cannot be read or while another thread holds one of
the engine's or scheduler's locks (`sched._fork_locks`, `sass_sched.fork_locks`), so a child never stalls on one.
On a 728-row kernel the patch went from about 4,000 to 3,400 to 3,600 ms and the mode diff from 313 to 57 ms. The
op's thread did less than half the work, but it waits for the seamed child for most of what it saved, because on
a loaded box the children compete for cores and pay copy-on-write faults.

**The floor memo.** Each later patch's two forked fills asked the floor chain about 12,000 times each, the same
queries with the same answers as the previous patch, and a child's memos died with it.
`stall/floor_memo.py` keeps those answers in the kernel worker, at most 65,536 of them (`MEMO_MAX`). It is on only
inside `sass_sched.share_scope(identity=...)`, which kerneltools opens for each kernel of an apply. An answer is
kept under the block's verifier identity, the chain, the revisions of the floor maps, the knobs and what each
engine call reads again (the silicon rules, the environment, the timing law's digest and the WAW law's inputs,
which `stall_laws.pinned_law_inputs` reads once per engine call). A child hands back the answers it computed, and
the parent keeps them only under a prefix it made itself. While an `rsi_core.identity` reading is open the memo
neither keeps nor serves, because a kept answer cannot note the files its computation read.
`SASS_SCHED_SHARE_CHECK=1` computes every kept answer again, and a test that patches the chain's code between
two blocks calls `floor_memo.clear()` first. Measured with an earlier form of the memo, the seamed child went
from 1,775 to 1,321 ms and the patch from 3,468 to 3,037 ms; from the third patch neither child computed a single
floor. KernelScope forks the mode diff's reference child at the patch's level, outside every kernel's block, so
that child has no floor memo.

**Warming the first patch's settle.** The first patch after a worker's warm-up spent about 0.65 s more in the
junction settle than later ones, asking the timing law about the kernel's own instruction forms. The worker's
warm-up (`serve/inline_sass_warm.py:_warm_steps`) has a third step, `settle`, which asks the settle's engine calls
(`sched.warm_settle`) on the kernels of the current build that a patch changes. It decodes only kernels of at most
1,000 rows (`WARM_SETTLE_MAX_ROWS`), stops after 10,000 decoded rows (`WARM_SETTLE_DECODE_ROWS`) and walks at most
2,000 (`WARM_SETTLE_ROWS`), and it asks the worker's quiet gate before each engine call, because each holds the
scheduler's posture lock through its walk. The first settle went from about 910 to 310 ms; the step itself takes
about 0.8 to 0.9 s off the patch's path.

## 6. The first patch in a fresh kernel worker

A kernel worker is forked from the warm zygote, so it inherits the scheduler engine and the bundle's deep check
(a fork's check took 2.2 ms against 3,500 ms cold, and `load_sched_engine` 4.8 ms against 9.3 s to build it).
What a fork cannot inherit is the engine's `sass serve` assembler child, because `sass_client` drops a process's
servers at every fork. A fork's first assemble batch starts its own child, 717 to 863 ms for sm_103a, and the child
holds about 313 MiB.

So a worker whose kernel holds `__sass__` blocks starts that child at once, on a thread of its own
(`inline_sass_warm.start_assembler`, called from `serve/op_worker.py:_prewarm_phases`), but only while the engine
is already resident and the box is not busy. `bind` in the first patch went from 554 to 9 ms. The price is memory:
a worker whose first op is a build carries the 313 MiB child at its compile peak, and a worker whose ops never
patch holds it until it gives its idle engines back after 5 idle minutes (`op_worker._ENGINE_IDLE_S`,
`park_idle_engines`). A worker is reaped after 15 idle minutes (`KSCOPE_WORKER_IDLE_REAP_S`).

A fresh fork's first patch still takes about 4.5 s more than a warm one, mostly in assembling and scheduling and
in the op outside the engine's own timings. Which of that is per process, and so could move into the zygote, has
not been profiled.

## 7. A new kernel from a template

`kernel_new` does everything before it replies, because the person must be able to see and edit the kernel when
it opens: the build (phase A and B), the template's launch plan, and for a template with a block the inline SASS
patch with the oracle gate inline, so failed bytes never become a version. Two designs cut its wait.

- **The patch's cold loads run beside the build.** For a source with `__sass__` text, `kernel_new` runs the
  warm-up's engine and editor steps on a thread from before the build to the end of the op
  (`inline_sass_warm.warm_beside`). The thread stops before its next step once the op is done and is joined before
  the kernel's family hold is released, so it never outlives the op; it leaves out the `settle` step, which would
  read the new build beside the op's own first patch. Before, `bind` waited 400 to 1,250 ms on the assembler
  child's first table build. For `sass_playground` the patch went from 1,825 to 931 ms, while the build got about
  200 ms slower, mostly in `disasm`, whose parse shares the interpreter with the warm-up.
- **The dialog awaits only the index.** It opens the kernel through the kernel's index row, whose `live` flag says
  whether the editor writes to the kernel or to a `_live` copy (`webui/liveedit.js`), and the whole kernel list
  only repaints the picker behind the open (`refreshAfterCreate`). For about 1 s after the open the new kernel has
  no picker row. The dialog went from 3.6 to 1.9 s for `warp_sum` and from 5.4 to 3.5 s for `sass_playground`.

The served artifact, every cubin in the kernel's directory, the source and both plan files had the same sha256
with the code before and after.

## 8. The kernel list

`GET /api/subjects` (the picker's list, 2.5 to 3 MB) and MCP `list_kernels` took 2.4 to 4.1 s per call on the busy
store, and 7 to 8 s in the 20 s after a restart. A profile showed the same GPU catalog file parsed 5,649 times per
call and 2,099 artifact paths resolved one at a time. Four designs followed, each giving the same answer for the
same store state.

- Artifact paths of scratch rows and of every project's targets resolve in one bulk read per answer.
- A project target's plan peek uses the evaluation `plan_lookup.locate` has just read.
- A scratch row's function names, their count and its source's line count come from its version descriptor,
  which `versions.version_descriptor` writes from the same artifact by the same rules. The list reads the
  artifact only when the descriptor cannot say them all (an import, a lineage another writer set, or a
  descriptor not of the shape `version_descriptor` writes), at most 0.25 s of such reads per call
  (`serve/subjects.py:_SUBJ_FN_BUDGET_S`) and only for artifacts up to 8 MiB (`_SUBJ_FN_MAX_BYTES`). Before, a cold
  listing took about 98 calls to fill every row's functions. One row's names may add at most 16 KiB of JSON
  (`FN_NAMES_MAX_BYTES`); a longer list says `functions_cut` with its true `n_functions`.
- After a build the page reads only the rows that build can change (`GET /api/subjects?file=`, 1 to 2 KB, 340 to
  570 ms beside a patch) instead of the whole list (7.9 to 8.7 s beside the next edit's requests).

The first three took an answer from about 970 to 610 to 650 ms at the same load. What is left is mostly path
resolution (about 200 ms, three realpaths and three decodes of the version row per row) and plan peeks (about
150 ms).

## 9. The serve's memory and CPU

These keep more people's work on one box and cut a few first-op waits. Each was measured on a scratch serve over
the copy of the busy store, with the code before and after run back to back.

| change | before | after |
|---|---|---|
| a build keeps the split cubin's `nvdisasm` listing in the kernel's store | first cold patch after a build 3,493 ms, its decode 593 ms | 2,515 ms, decode 56 ms |
| `GET /api/status` drops a block the page never read | 125.4 ms and 209 KB per read | 24.2 ms and 21.6 KB |
| one read-only parse of each schema per process | worker private memory 213 to 238 MiB, `kernel-prefetch` 383 to 588 ms | 121 MiB, 2 to 11 ms |
| shared system headers enter a process-wide steady memo | `collect:reuse` 56 to 67 ms of one core per rebuild | 4 ms |
| the zygote also warms another arch's inline SASS engine (`KSCOPE_ZYGOTE_EXTRA_ARCHS`) | that arch's first inline SASS op 4,476 ms and 935 MiB private | 2,146 ms and 325 MiB, with 720 MiB more in the zygote |
| clang translation units leave their reference cycles when a build ends | a `warp_sum` worker 495 MiB after 25 rebuilds | 282 MiB, one live unit |
| the page's probes during an op read narrow endpoints (`/api/gpu_queue` and the worker list), not the whole status | 20.6 ms of serve CPU per round | 2.7 ms |

`KSCOPE_ZYGOTE_EXTRA_ARCHS` is empty by default (`serve/zygote.py:extra_archs`), and a personal serve ignores it,
because each extra arch costs the zygote about 720 MiB. It pays off only where many workers run inline SASS on an
arch other than the serve's own.

## 10. A GPU run's own serve time

A run on a B300 spent 3,904 ms in the serve's `h5` stage after the GPU's reply, for a 15 KB `.h5` file.

- **The `.h5` rule read every plan file.** The rule that keeps each kernel's two newest runs' files
  (`serve/run_h5.py`) spares any run a saved plan names, and it read every plan file of every kernel to find them:
  28,570 files and 316 MB on a large workspace, 1,112 ms with a warm page cache and seconds with a cold one. Each
  process now remembers a file's run ids under its stat signature, and the memo is saved in the workdir
  (`.h5-plan-names/memo.json`) because a run's worker is spawned rather than forked and would otherwise start
  empty. A new process's first call went from about 4,200 to about 300 ms. A save takes 98 to 150 ms, so it waits
  until 200 plan files were read since the last one (`_SAVE_AFTER_READS`), and the saved memo holds only for the
  code that made it (`code_identity`).
- **The rule runs after the reply.** A kernel worker runs the prune right after it sends the run's reply
  (`prunes_after_reply`), and the stage is split into `h5:prune` and `h5:attach` so a slow `h5` says which part was
  slow. A run written on a helper thread (an early run, or a patch's pending run) still prunes inside the write.
- **The page reads a pending run's result at once.** It sends `wait_s: 2` with `api/run_result`
  (`webui/sassedit_press.js`), and the serve holds the read until the run ends or 2 s pass, where the page used
  to wait 250 ms to 2 s between reads.

On a kernel without a block the run starts as soon as the build's first cubin exists (`serve/early_run.py`), so
the result can be painted before the loop ends.

## 11. Smaller rows

| action | ms | note |
|---|---|---|
| Build pressed with nothing changed, with a block | 1,185 | the patch is applied again in full (708) |
| Build pressed with nothing changed, without | 426 | |
| `propose_version`, same source | 56 | the build memo |
| `source_preprocessed` | 380 to 4,420 | grows with the artifact (71 KB to 53 MB) |
| `GET /data/<kernel>.json` | 6 to 111 | 71 KB to 53 MB |
| `state`, `patches`, `runs`, `undo_list`, `exp_tree`, `ref_set` | 2 to 12 each | |
| `sass_textedit`, the dump the page reads after each build | 50 to 78 | |
| first page load, cold browser cache | 1,720 | DOMContentLoaded 850 |

A page load used to make 219 requests. The shell now names its own files in packs, immutable under their token,
whose scripts its content security policy names by hash (`serve/shellpack.py`), so a cold load asks for about 17
files and a warm one for none.

Not measured yet: the armed `ktime`, `trace`, `sass_trace` and `profile` steps (the bench does not arm them the
way the page's control does), the per-function reads such as `get_version` and `sass_pane`, and the page's own
work after a patch reply.

## 12. What a CUDA edit's first reply waits for

In split-first mode (the default) a CUDA edit's first reply waits for the parts view that phase B publishes: the
split search, the split compile and the split's `-gi -hex` listing, one after another, while the original compiles
beside them.

**Two dependency scans start with the request, beside the compile.** They are the build memo's own scan
(`nvcc -M`, `buildmemo.AsyncDepScan`) and the record's device-pass scan (`nvcc -E -cubin`, `buildmemo.BesideScan`).
On a small box they take CPU time from the compile, so it is tempting to start them once the first view is out. But a
scan that starts after the compile cannot vouch for what the compile read. A header that the compile read and that is
removed before the scan reaches it (an `__has_include` that later fails, a deleted shadowing file) is missing from the
scan's rows. Every check after the scan looks only at the files it names, so the memo would map the cubin to an input
set without that header, and a later build would reuse it. Starting both with the request keeps that window as short
as it can be.

**Twins share a listing.** When the split's code is the original's (`nvtools.declare_twins`), the split's listing is
rendered from the original's where the door already holds that one (`nvtools.renders_split`). A rendering that is
refused leaves the split to run its own pass.

## 13. A later patch that changes an instruction

A later inline SASS patch usually changes one instruction's operands, which leaves the cubin's length alone.
`sassedit/ctrl_delta.py` can render the listing of such bytes from the cubin before them, but nothing accepts a patch
by a rendering. **The oracle gate's verdict on a changed instruction is `nvdisasm`'s own pass over the whole cubin**
(`nvtools.lists_clean`), because the patch's records, the history's `"passed"`, the verification store and the
version, all follow the gate's answer at once. The version snapshot reads the same listing, so one run serves both. A
pass that fails or reaches a bound accepts nothing, and the gate then runs its own `-g -hex` pass.

Bytes that differ from accepted bytes only in scheduling bits still get a rendered listing, which no whole pass
checks.

## 14. The pause before an automatic build

The page builds once the editor has been idle for `edit.idleSeconds` (`webui/settings_schema.js`), 0.5 s by default.
While the setting is at its default, an edit inside a `__sass__` block waits only 0.2 s (`webui/liveedit.js`
`autoDelayMs`), because its build reuses the last compile. Any other delay that a person chose holds for every edit.

A short delay costs builds, because each pause between keystrokes that is longer than the delay starts one. The gaps
between a person's keystrokes average 0.24 s (Dhakal et al., CHI 2018, 136 million keystrokes), close to 0.2 s. Inside
a block such a build is a memo hit, and any other edit starts a compile, which with `nvcc` takes about 1.8 s of CPU
each time.

- **What counts as inside.** Everything that changed since the last build lies between the braces of one block of the
  built text, in one file, with no brace added or removed (`liveedit.js` `onlyRowsEdited`).
- **A build that no newer edit cancels cheaply keeps 0.5 s.** That is a project's build, which writes the source to disk
  before it compiles, and the build after an automatic one of the same document that started a GPU operation or fell
  back to an unphased retry.
- **An error waits for a pause.** An error in the text that an automatic build built shows only once the editor has
  been idle for 0.5 s, and never for text the person has typed past (`webui/livebuild.js` `holdsAutoFailure`).

## 15. The trip to a Modal studio

Every request from the page to a studio on Modal costs a fixed toll before the serve sees it, and an edit pays it
once for each request that must wait for the one before it: twice for a CUDA edit (the build, then the SASS pane's
columns) and three times for a SASS edit (the marked build, the patch, the columns). The serve's own time for a
cheap request is under a millisecond, so the toll is all transport. These numbers come from a laptop and
from the workstation, both in Europe, against a test deployment and a throwaway app of the same endpoint type
(December 2026; medians of 12 to 15 requests on one kept-alive connection unless a row says otherwise).
`studio/cloud/trip_probe.py <studio address>` measures a deployment's toll again in a few seconds and needs no
sign-in. Its first GET wakes a stopped studio (7 s on the test deployment), so the probe reports that one apart from the median.

**Where the toll goes.** A request to `*.us-east.modal.run` enters Modal in Virginia, because the web functions
set no `routing_region` (`app.py` `ROUTING_REGION`). Modal turns it into a function call (each reply carries a
`modal-function-call-id` header), and Modal's runtime inside the container hands it to the front door through an
ASGI-to-HTTP relay (`web_server_proxy` in Modal's `_runtime/asgi.py`). The door then proxies it to the serve.

| part of one request | ms | how it was measured |
|---|---|---|
| network round trip, Europe to the us-east ingress | 86 to 90 | TCP connect from a laptop and from the workstation |
| network round trip, Europe to the eu-west ingress | 17 to 26 | the same |
| Modal's ingress, function call and relay | 30 to 60 | a GET of a tiny server behind `@modal.web_server`, minus the round trip |
| the door and its proxy to the serve | about 0 | the test deployment: the door's own `/_kg/login?signed-in` 204, a proxied `api/gpu_queue` 200 (handler 0.8) |
| the container placed away from the ingress | 30 to 70 for a small reply, more for a large one | the test deployment, deployed with no region, below |

The test deployment was deployed with `--region ''`, so Modal may place its container anywhere while requests still enter in
us-east. Within 25 minutes it restarted twice, and the same door GET cost 198 to 204 ms with the container in
eu-west (Azure; laptop and workstation, n = 12 each), 130 ms in us-east (Azure; laptop, n = 12) and 157 to 172 ms in
us-west (Azure; workstation and laptop, n = 15 each); at 06:16 UTC it woke in us-central (GCP) and cost 139 to 150 ms
(laptop and workstation, n = 15 each). The 147 to 299 ms per request that earlier probes reported came from
that placement and from shared load; a studio whose container is in us-east pays about 120 to
147 ms from Europe. The owner console's
status now shows a Placement row with the container's region and cloud, and a note when it is not where requests
enter (`_app_control.placement`).

**What does not matter.** HTTP/1.1 and HTTP/2 cost the same (204 and 200 ms on the test deployment). The ingress closes a
connection after 300 s of quiet: Chromium's HTTP/2 connection and Python's HTTP/1.1 one were both kept after 290 s,
the HTTP/1.1 one was closed after 300 s, and after 330 s Chromium opened a new one, which cost that request 171 ms
of TCP and TLS from the workstation and 13 ms of DNS. The page's kernel-open say (`webui/app_load.js` `sayKernelOpen`) goes
every 5 minutes for 2 hours after the last use, and at once at the first use after that, so the say, not an edit,
nearly always pays for a new connection, and nothing needs to change for it. Modal advertises HTTP/3, but Chromium stayed on its HTTP/2 connection with QUIC
allowed, and with QUIC forced its first request failed (`ERR_QUIC_PROTOCOL_ERROR`, from the workstation), so a page falls back
to HTTP/2 and HTTP/3 plays no part here. A 90 KB reply arrives in the same round trip as a 20-byte one, even
after a quiet spell (124 ms against 120 ms), and a 44 KB gzipped file from the test deployment took 214 ms like any other
request, so the size of a build reply (about 85 KB gzipped) costs only its transfer time. The door already turns
Nagle off, and it relays an `application/x-ndjson` reply piece by piece (`_frontdoor_proxy.py` `_proxy_stream`).

**Other endpoint types and regions,** measured with the same tiny server in each (from the laptop; the workstation agreed within
a few ms). The network round trip was 86 to 90 ms to us-east and 21 to 26 ms to eu-west.

| endpoint | small GET | 90 KB reply after 1.5 s quiet | WebSocket echo |
|---|---|---|---|
| `@modal.web_server`, us-east (today's type) | 120 to 147 | 124 | 126 |
| `@modal.asgi_app`, us-east | 117 | | |
| `@modal.asgi_app`, container in eu-west, requests entering in us-east | 195 | | |
| `@modal.web_server`, routed and placed in eu-west | 58 to 64 | 66 | 48 |
| `@app.server` (`*.modal.direct`), us-east | 92 to 94 | 277 | 93 |
| `@app.server`, routed and placed in eu-west | 42 to 54 | 94 | 54 |
| `modal.forward` tunnel to a plain HTTP/1.1 server, container in us-east | 87 | 95 | |
| `modal.forward` tunnel, container in eu-west | 22 | 24 | |

Modal's ingress itself is quick: its own 404 for an unknown function came back in 97 ms, 7 ms over the round trip.
The 30 ms or so that `web_server` and `asgi_app` add is the function call into the container, and `asgi_app`
saves nothing over `web_server`, whose relay is an ASGI app. A Modal Server's proxy adds only about 4 ms, but a
reply larger than one TCP window after a quiet spell pays two more round trips (277 ms against 99 ms at once),
which looks like TCP slow start after idle on its path, so it would lose on the build reply what it gains on small
requests; it also answers 503 "no upstreams available" during a cold start instead of holding the request. A
WebSocket through `web_server` saves at most 20 ms per message over a request. A tunnel costs nothing beyond the
round trip, even for a large reply after a quiet spell, and Modal's relays put its entry near the container: from
the laptop, 22 ms to a container in eu-west.

**An edit's two requests, end to end.** The same plain HTTP/1.1 server, reached through `@modal.web_server` (as the
studio is) and through a tunnel to the same port, timed a CUDA edit's transport: a POST of 4 KB answered with
85 KB, then a GET answered with 20 KB, one after the other, after 1.5 s of quiet. The four arms took turns within
the same 90 seconds, 12 edits each (medians, quartiles in brackets):

| transport | from the laptop | from the workstation |
|---|---|---|
| `web_server`, container in us-east | 249 (245 to 255) | 236 (227 to 243) |
| tunnel, container in us-east | 177 (175 to 179) | 169 (168 to 169) |
| `web_server`, container in eu-west, requests entering in us-east (the test deployment's first placement) | 505 (497 to 512) | 495 (481 to 501) |
| tunnel, container in eu-west | 51 (50 to 52) | 32 (31 to 33) |

An independent check repeated this with a fresh throwaway app 13 minutes later (06:19 to 06:24 UTC, 12 edits per
arm, arms interleaved, medians with quartiles) and added the arm that option 3 below relies on:

| transport | small GET, laptop | edit, laptop | small GET, workstation | edit, workstation |
|---|---|---|---|---|
| `web_server`, container in us-east | 127 (123 to 131) | 278 (272 to 284) | 120 (119 to 124) | 261 (256 to 281) |
| `web_server`, container in eu-west, requests entering in us-east | 193 (192 to 195) | 552 (549 to 557) | 195 (191 to 206) | 552 (547 to 624) |
| `web_server`, routed and placed in eu-west | 62 (61 to 64) | 155 (152 to 157) | 61 (60 to 63) | 151 (146 to 165) |
| tunnel, container in us-east | 89 (88 to 90) | 183 (181 to 185) | 80 (80 to 81) | 162 (162 to 163) |
| tunnel, container in eu-west | 26 (25 to 28) | 59 (57 to 60) | 21 (21 to 22) | 43 (43 to 43) |

So a container away from the ingress costs about 70 ms more on a small request but about 270 ms more on an edit's
two requests, because the 85 KB build reply crosses the ocean between the ingress and the container in several
round trips. That makes an unpinned studio worse for the edit loop than the small-GET rows above suggest.

**What would remove the toll,** in order of what it saves per edit:

1. A tunnel to the door, with the container near its owner: 22 ms per request from Europe, against 130 to 200 ms
   today. An emulated CUDA edit's transport fell from 249 ms to 51 ms, and from 505 ms with the container in
   eu-west behind today's ingress; a SASS edit has one request more. The container would open
   `modal.forward(PORT)` once it starts (after a memory snapshot's restore, since a snapshot cannot hold a live
   tunnel). The door at the stable address would send a signed-in person on to the tunnel's
   host with a one-time code, which the same door, listening on the same port, trades for a session cookie on that
   host, so the page keeps its relative URLs. The door already makes and spends such codes for the owner's sign-in
   links (`deploy.py open`, `_spend_code` in `_frontdoor_auth.py`), and its origin check compares a request's
   Origin with its own Host (`_foreign_origin`), so a page served from the tunnel's host passes it as it is. When
   the container goes away the page's requests fail, and it goes back to the stable address. Agents keep the
   stable address. Open questions: the tunnel's host changes at every container start; traffic through a tunnel
   carries no client address, so the door's per-network rules (sign-up challenges, visitors' builds) would see one
   network, and visitors and guests should stay on the stable address; Modal documents no price or limits for
   tunnels; and KernelBox's GPU calls and the Volume's commits from a container in Europe have not been measured.
2. One streamed reply per edit. Modal's ingress passes a streamed reply through as it comes: lines written 300 ms
   apart reached the laptop each about 115 ms after it was written (n = 6), and the door relays NDJSON already. If the
   build's reply carried the phase A view, then the SASS pane's columns, then the upgrade's verdict as lines of one
   reply, as `webui/kboxlink.js` already reads the own-GPU stream, a CUDA edit would pay the toll once instead of
   twice, and the upgrade would need no request of its own. A SASS edit's patch could ride the same way behind its
   marked build. Each request removed saves the whole toll, 120 to 147 ms on a us-east studio from Europe, so this
   also helps behind a tunnel, by less.
3. Without a tunnel, a studio routed and placed near its owner: from Europe, 58 to 64 ms per request in eu-west
   instead of 120 to 147 in us-east, and 151 to 155 ms for an emulated CUDA edit instead of 261 to 278. Modal sets
   a function's routing region only at its first deploy, so this needs a new app with a new address
   (`*.eu-west.modal.run`), and a pinned region costs 1.15 to 1.75 times on the Starter plan.
4. A pinned region, which `uv run deploy.py` doesn't set. Without one, Modal places the studio where it likes, which can
   cost 30 to 70 ms more per small request, and about 270 ms more per CUDA edit with the container in eu-west.

The throwaway apps behind these numbers ran in a Modal environment of their own, which was deleted
afterwards. To measure again, deploy a tiny HTTP/1.1 server behind each endpoint type and point
`trip_probe.py --path` at it.
