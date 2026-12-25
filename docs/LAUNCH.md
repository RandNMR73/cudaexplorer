# The launch page

    python3 explorer.py launch                     # the page, on an example
    python3 explorer.py launch FILE [VIEW]         # a recording: a file, an id from --list, or an example
    python3 explorer.py launch FILE --text         # what each view found, a sentence each; --json for data
    python3 explorer.py launch FILE memory --json  # one view. Lists are cut to 40 rows, and --all gives everything
    python3 explorer.py launch FILE --row 9        # what every view says of instruction #9
    python3 explorer.py launch --answer last       # the recording of the kernel a saved answer of `why` is about
    python3 explorer.py launch take KERNEL.cu      # record one on an L4. It costs 2 to 4 cents and asks first

One launch of a CUDA kernel is recorded once, and seven views read the recording. They run nothing and cost nothing. The page is at `/launch/`, behind **CUDA launch** in
every page's bar, and opens on `blend`, which fills all seven views. For a kernel of your own it gives the command, which costs 2 to 4 cents and asks first. Choose an instruction in any view, or in the listing, to see what every view says of it.

| View | Question | Its numbers |
| --- | --- | --- |
| Warps | When did each warp run, and what did it wait for? | measured |
| Lanes | How many of the 32 lanes did useful work? | measured, in up to 16 warps of one block |
| Memory | Which addresses did each load and store touch? | measured, in the same warps. Cache hits aren't known: they need hardware counters |
| Caches | Which cache would answer each load? | modelled, from those addresses |
| Registers | How many warps fit on an SM? | the counts are read from the build; how many warps fit is modelled |
| Units | Which unit runs each instruction, and whose result does it wait for? | read from the compiled code. Units never timed on an L4 are from a Blackwell card, and say so |
| Slots | Where do the schedulers' cycles go? | modelled, and **compared with a timed launch only once**. What it blames lost slots on was never checked. The page, the text and the JSON all say it |

Every view ends with a table of its numbers and where each comes from; in JSON that is `numbers`. [PERF_GPU.md](PERF_GPU.md#look-inside-one-launch) says what each rests on.

## The examples

| Example | What it is |
| --- | --- |
| `choose`, `particles`, `wide104` | real recordings from an L4, 2026-12-23, of small kernels written to have one problem each |
| `blend` | a real recording from 2026-12-24 of `gpu/slots_check.cu`, the kernel Slots was compared on. It has the compiler's scheduling, so all seven views work. Each warp's trace holds the first 511 of its 648 records |
| `gemm` | a real compiled kernel that was never launched here, so it has only Units and Slots |

The first three were made before `take` saved the compiler's scheduling, so Slots can't be shown for them.

## From an answer to a launch

A recording you take or open is kept in `~/.cache/kernel-explorer/launches`. An answer of `why` ends with the recordings of the same kernel, and so does the timeline page for a
saved answer. The same kernel means the same source, byte for byte, the same function and the same card; when the inputs differ, it says so. It is another launch than the one `why`
timed, because `why` doesn't record all of this. A timeline opened from a file doesn't carry the kernel's source, so it has no such link.

## The parts

`gpu/look.py` and `gpu/units.py` make the views. `launch/launch_view.py` adds the sentence, the sources, and what all views say of one instruction. `launch_api.py` has the
store and the page's calls, and `cli.py` the command. A backend offers such links from its own answers with `closer(kept)` ([ADDING_HARDWARE.md](../perf/ADDING_HARDWARE.md)).

    python3 launch/tests/test_launch.py
