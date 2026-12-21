# Load shedding: three levels that keep a self-hosted studio up under a crowd

When a self-hosted studio ([self-hosting.md](../self-hosting.md)) is overloaded, its owner can switch off the costly
work in three cumulative steps, so the site still answers everyone instead of going down. A level holds within a
second across the door, the serve and every person's serve, with no restart and no data lost, and it stays through a
restart and an update until it is set back to 0. Nothing is on by default.

| Level | What stops | What still works | Banner |
|---|---|---|---|
| 0 | nothing | everything | none |
| 1 | every GPU run (Run, Warp Timeline and ktime captures, traces, NCU profiles, sweeps, CompileIQ, every KernelBox job), the CPU work that only prepares one (a capture's check and plan, a run's dry run), and the CPU reads of stored GPU results (Warp Timeline's views and shard builds, traces, profiles, sweep results, captured values, and History's diffs of them) | compile, the SASS views, Inline SASS edits without a run, the ISA encyclopedia, the SASS Atlas | Busy: GPU runs paused |
| 2 | level 1, plus every sign-up and sign-in: everyone but the owner sees what a visitor sees: the door's preview, or its sign-in page where it shows that browser no preview | guest compile mode where the preview takes visitor builds, reading where it does not; every account and its kernels are kept | Busy: guest mode only |
| 3 | level 2, plus every op that runs a tool: compile, nvrtc, ptxas, the assembler's checks, the scheduler, Inline SASS edits and patches, imports | the page, the ISA encyclopedia, the SASS Atlas, share links, and the stored views of existing kernels | Busy: view only for now |

The banner shows those few words, and hovering shows one sentence more. Every refused request gets HTTP 503 with
`code: "shed"`, the same words, and `Retry-After: 300`, and the page never sends it again by itself.

## Commands

Run these as the user the studio is installed under.

| What | Command |
|---|---|
| Status | `cudaexplorer shed` |
| Level 1 (no GPU) | `cudaexplorer shed 1` |
| Level 2 (also no sign-in) | `cudaexplorer shed 2` |
| Level 3 (also view only) | `cudaexplorer shed 3` |
| Off | `cudaexplorer shed 0` |
| What still runs | `cudaexplorer quiet` |

`cudaexplorer shed` prints one line, such as `load shedding: level 1, "Busy: GPU runs paused", since 2026-12-18
16:40:02Z`. `cudaexplorer status` carries the level as `"shed"`. A level can go up or down in any order, and each
command takes effect on the next request.

The owner can also switch it from the owner console (`/_kg/console`, the Load shedding row of the Deployment card,
shown once the console connects), which writes the same file through `/_kg/api/shed` and leaves an audit line.

## What people see

- **Work already running** when a level goes up finishes within its own caps (a person's GPU call holds the GPU at most
  60 s, KernelBox's queue holds at most `KBOX_MCP_MAX_QUEUE` jobs, and builds keep their op timeouts) and its result
  can be read. Nothing is cancelled, because cancelling would reach into other people's runs and stores, and the load
  falls as soon as new work stops. A run that a restart or an update hands over goes on too. A GPU job that reaches
  KernelBox's admission after the level rises is refused there, while one already admitted and waiting for a GPU still
  runs. A phased build's early run, or its second build, is not collected once a level refuses it, because a miss
  would start it again, so its page shows the level's words. `cudaexplorer quiet` counts what still runs.
- **A signed-in person at level 2** sees the banner with a "Continue as guest" button when their tab's activity poll
  next answers, and their open tab's next action is refused with the same words. A reload shows them what a visitor
  sees. Where the door shows that browser a preview that takes visitor builds, that is the guest page, where they can
  compile as any visitor can and a reload keeps their guest edits. A preview without visitor builds is for reading
  only. Where the door shows that browser no preview (it has none, or its preview is by invite link and the browser
  holds no invite), the reload goes to the sign-in page, which says that sign-ins are paused. Their session is not
  ended and their data is untouched, both their workspace on the machine and what their browser holds (unbuilt
  edits, which the guest page names them to keep: `door_preview.for_shed_person`), so at level 1 or 0 their next
  reload signs them back into their own workspace with it. Their person's serve gets no traffic and rests after its
  usual idle time.
- **Someone signing up** at level 2 or more, through an invite, the public link or a temporary account, is told the
  level's words, and nothing is spent, so the invite stays good for later.
- **Temporary accounts** are kept and expire on their usual rule, which load shedding does not change.
- **Visitors** see the banner where the door offers temporary accounts (the page asks the door's visitor state as it
  loads and as the Welcome opens), so a visitor's banner changes only then. Elsewhere they see a refusal's words when
  an action is refused.
- **The owner** is never signed out. At level 2 or more the owner signs in only with a one-time code made on the
  machine, or with the owner token: `cudaexplorer open --owner` prints a link. Password sign-in is refused for
  everyone, the owner included, with the same answer for any username. A proxy in front that limits failed sign-ins
  may still count each refused try, so use the link rather than retrying a password. The owner's own requests meet
  levels 1 and 3 like everyone's, so set the level back to work on the GPU.
- **The owner's console** still adds people and invites at level 2, but nobody can sign in with them until the level
  is below 2, and a person's sign-in link lasts only 10 minutes, so make links after lowering the level.

## After a rollback

The level lives in the serve's work directory, which `cudaexplorer rollback` may put back from a store snapshot. After
a rollback, run `cudaexplorer shed` and set the level again if it changed. An update keeps the level, and its smoke
check runs at level 0 on its own copy of the store, so it can still compile and run while the site sheds load.

## How it works

One file, `~/.local/share/cudaexplorer/data/kscope/work/.shed-level`, holds the level and the time it was set
(`core/rsi_core/shed.py`). No file is level 0, and so is a file that does not read as a level, because shedding must
never lock people out by mistake; `cudaexplorer shed` names such a file. Each reader takes one stat per request and
rereads only a changed file.

| Level | Enforced at | File |
|---|---|---|
| 1 | the serve's dispatch, for every transport, before any work is queued (a run a restart hands over passes) | `studio/kernelscope/src/lineinfo_split/serve/dispatch.py`, rule in `serve/shed.py`, op sets in `serve/gpu_ops.py` (`GPU_OPS`, `gpu_use`, `GPU_READ_OPS`) |
| 1 | the serve's two GET routes that read a stored GPU result without the dispatch | `serve/handler.py`, the routes in `serve/shed.py` (`GET_OPS`: `/api/profile_report`, `/api/h5_raw`) |
| 1 | the people front, for those two GET routes too, so a refused person's serve is not woken (a body too large for the front to read is refused by the person's serve, which has the level from the front's header) | `serve/people.py` |
| 1 | KernelBox's GPU admission, for any client and any background path | `studio/kernelbox/python/kernelbox/mcp/gpu_queue.py` (`_check_queue_admission`; the supervisor names the file in `KBOX_MCP_SHED_FILE`) |
| 2 | the door: sign-ups, sign-ins, persons served as visitors | `studio/cloud/_frontdoor_auth.py`, `_frontdoor_signup.py` |
| 3 | the serve's dispatch: what a serve started with `--no-allow-run` refuses (the op table's `hermetic` flag) | `serve/shed.py` |
| 3 | the door, for a visitor's build, before it reads the request | `studio/cloud/_frontdoor_preview.py` (`_visitor_build`) |
| any | the owner console's switch | `studio/cloud/_frontdoor_admin.py` (`/_kg/api/shed`), `studio/cloud/console.html` |

The banner's words come from `rsi_core.shed.WORDS`, through the activity poll (`/api/activity`'s `shed`) and the
door's visitor state, and `webui/shedbanner.js` draws them. A cancel and a pending run's or a CompileIQ campaign's
status and result always pass (`serve/shed.py`), and an agent's named MCP tools meet the same rule
(`serve/mcp_binding.py`). At level 3 a stored view whose disassembly is not cached yet still runs the disassembler
once, because showing it needs that. Load shedding is separate from the door's automatic busy rule
(`studio/cloud/door_load.py`), which still refuses new accounts and visitors' builds while the machine is overloaded.
A studio on Modal keeps no level file, so none of this applies there.
