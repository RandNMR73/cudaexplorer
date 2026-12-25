# The roofline

    python3 explorer.py roofline                          # the page, on an example
    python3 explorer.py roofline FILE.c[:FUNCTION]        # count and time a C or C++ function and its loops on this Mac
    python3 explorer.py roofline FILE.cl --chip gfx942    # an OpenCL or HIP kernel in AMD's emulator: counts, no time
    python3 explorer.py roofline particles                # a recorded launch of a CUDA kernel: a file, an id or an example
    python3 explorer.py roofline REPORT_FOLDER            # a Tenstorrent report, an operation at a time
    python3 explorer.py roofline --answer last            # what a saved answer of `why` is about
    python3 explorer.py roofline --compare BEFORE AFTER   # two attempts, by their ids from --list
    python3 explorer.py roofline --ceilings [CHIP]        # the most a chip can do, and where each number is from

Add `--text` or `--json` to print it. The page is at `/roofline/`, behind **Roofline** in every explorer's bar. Agents call `roofline/limits` and `roofline/ceilings` through the profiler's tools.

It answers three questions about a kernel, a function or a loop: does arithmetic or memory limit it, how far is it from that limit, and what should you go after next.

## How to read it

Each ceiling gives a least time: so many operations, or so many bytes, at the most the hardware does. The real time can't be shorter than the longest of them. So a point's **share** of a ceiling is that least
time over the real one, and one over the share is the most that is left without changing the work.

- **75% or more** of a ceiling: that ceiling limits it. Under memory, move fewer bytes. Under arithmetic, use better instructions.
- **40 to 75%**: the ceiling is close, and something else takes time too.
- **Less**: no ceiling explains the time. It waits: for earlier results, for memory's latency, for branches. A roofline can't say which. `explorer.py cycles` and `why` can. For a C function, `floors` (`roofline/FORMAT.md`) also gives the least time its chains of dependent work take: a sum in order, for one, is held by those and not by arithmetic or memory.
- **Above 100%**: can't be, so a count or a ceiling is wrong. It says so and gives no share.

On the chart, up is faster and right is more arithmetic for each byte. **Bytes counted at** chooses the level. A point is held to that level's slanted line only, because each level has its own bytes.

What it suggests comes with the most it could give and the condition it depends on. Those are upper bounds, not forecasts. A suggestion that would lift a ceiling the point isn't near is left out.

## Where the numbers come from

| Hardware | Operations | Bytes | Time | Ceilings |
| --- | --- | --- | --- | --- |
| C and C++ on an Apple Mac | counted from the instructions that ran | L1 counted; L2 and memory modelled, by a cache simulated on the real addresses | measured | measured per cycle, and `modelled` where only a part of it was |
| NVIDIA, from a recorded launch | counted in the traced warps, taken to hold for all | L1 and shared memory counted; L2 and memory modelled | measured in the recording | measured on an L4, and NVIDIA's peak |
| AMD, `.cl` and `.hip` | simulated by the emulator | first cache and LDS simulated; the rest modelled | **none**: the emulator has no clock | AMD's published peaks |
| Tenstorrent, from a report | modelled, from the tensors' shapes: matrix multiplies and element-by-element operations | modelled, from the shapes of tensors in DRAM | measured, by the device's log | the makers' rates × the cores used, by fidelity |
| RTL designs, and any other saved answer | **not known** | the answer's own paths | the answer's own | the answer's own limits, so shares and no chart |

Several C loops of one function are points of their own. When they run one after the other there is a time axis as well. Loops entered too often to be timed without slowing them are one point, and it says so.

## Where it says little or nothing

- **Pointer chases** and other code that waits on latency. The answer says that the roofline says little, not that memory's bandwidth is the problem.
- **AMD kernels** have a place from left to right and no height until somebody times them on a card.
- **Tenstorrent operations** other than those above have their time, and no operations.
- **CUDA files that were never launched**: record one first (`explorer.py launch take`, 2 to 4 cents, asks first).
- **Python, Rust, x86 builds, Linux, other CPUs and the boards**: refused, with the reason. None has a measured rate of arithmetic here, or a count of what ran. Points counted elsewhere can be read from a file: see
  [its format](../roofline/FORMAT.md).
- **Energy**: there is no energy roofline yet.
- **Recordings that were cut**: everything is "at least", and no gain is promised.

## The ceilings of a Mac

`python3 roofline/measure_mac.py` measures them: 30 kinds of instruction (64, 32 and 16-bit floats, bfloat16, whole numbers of 8 to 64 bits, one at a time and in vectors), the matrix unit through Accelerate, and L1, L2 and
memory for five mixes of reads and writes. One performance core, one efficiency core, all of each, and all together. It takes a few minutes on a quiet Mac, and leaves out samples where a thread lost its core.

Until it has run for a chip, the facts in `chips/` and `cache/chips/` stand in. Then rates of arithmetic are instructions a cycle, measured, times the numbers in each, and are marked `modelled`. So are several cores, as that many times
one, and a mix of reads and writes worked out from each alone.

## Tested against

`roofline/tests/programs/expected.json` holds answers worked out by hand before the first run. Two were wrong: the bytes of the blocked multiply, and how close the
polynomial comes to its ceiling. They are still there, with the corrected working beside them, and so is a first explanation of the polynomial that didn't hold.

| Program | Operations | Bytes |
| --- | --- | --- |
| triad, 4,000,000 elements | exact | exact at L1, L2 and memory |
| triad that fits L1 | exact | exact, nothing below L1 |
| matrix multiply, 256 × 256 | exact | exact at L1, 0.4% more than expected at L2 |
| the same in blocks of 32 | exact | my L2 answer was wrong; the corrected one matches |
| polynomial in registers | exact | exact. It reaches 48% of the ceiling, not the 70% expected: the compiler sets a constant before each multiply-add, and that takes a unit too |
| the same with the constant in a register | exact | exact. Predicted above 55%, reached 62%, in 1.27 times fewer cycles |
| sixteen sums in registers | exact | exact. Predicted above 70%, reached 87% |
| three loops | exact, for each loop | exact at L1, for each loop |
| pointer chase | none, as expected | exact at L1 |
| one field of a struct, on an L4 | as worked out from the source | as worked out |
| matrix multiply on a Blackhole | from the shapes | its least time is within 0.2% of tt-metal's own model |

    python3 roofline/tests/test_roofline.py
