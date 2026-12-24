# AMD GPU explorer

An OpenCL C or HIP kernel beside its AMD assembly, linked by line, with the registers it needs, how many waves fit on a SIMD, and what each
wait instruction waits for. For MI200, MI300 and MI350 (CDNA 2, 3 and 4), RX 7900 (RDNA 3) and RX 9070 (RDNA 4).

    python3 explorer.py                                             # http://127.0.0.1:8770/amd/
    python3 explorer.py open amd/examples/saxpy.hip                 # a file of yours
    python3 explorer.py amd amd/examples/many_registers.cl          # the same as text (--chip, --asm, --json)
    python3 explorer.py amd amd/examples/saxpy.cl --run             # run it in AMD's emulator (--kernel, --input x=5000, --input grid=64x64)
    python3 explorer.py amd program.hsaco --kernel NAME [--run]     # any language: a built code object, or .cpp .rs .mlir .ll
    python3 explorer.py lower amd/examples/saxpy.cl --list          # every form it takes on the way to the bytes (--form mir-final)

![A kernel, its assembly, its registers and how many waves fit](../docs/amd-registers.jpg)

It needs Homebrew's `llvm` and nothing of ROCm. There is no AMD card, so **there are no times**. Kernels run in AMD's emulator, if you set it up.

## Without ROCm

Clang has AMD's back end built in. What ROCm adds is headers and a device library, and [include/gpu.h](include/gpu.h) stands in for the part
most kernels use: work-item functions, barriers, atomics and maths, made from Clang's own builtins. It goes in front of your source, and
`#include <hip/hip_runtime.h>` finds it too. A call to anything else, such as `pow` on doubles, builds but can't link, and the page names it.
ROCm's compiler is a different version of Clang and may choose differently.

## Where each number comes from

| Shown | From |
| --- | --- |
| Assembly, bytes, lines | Clang's assembly, and the finished object read back with `llvm-objdump` |
| Registers, local and scratch memory, arguments | the metadata in the object, which is what the GPU's driver reads |
| Waves on a SIMD | Clang's `kernel-resource-usage` remarks |
| How many waves would fit with fewer registers | the same remarks, for 64 small kernels that each touch a different register |
| What a wait waits for | worked out here from the counters each instruction raises, along the straight path to the wait. Where a jump also leads there, it says so |
| Every instruction's encodings | LLVM's assembler and disassembler, see below |
| Cycles until a result can be used | LLVM's scheduling tables, labelled Modelled |

## Running a kernel

![A loop where half the lanes are switched off, seen in the emulator](../docs/amd-run.jpg)

    python3 explorer.py amd-setup

fetches [rocjitsu](https://github.com/ROCm/rocm-systems/tree/develop/emulation/rocjitsu), AMD's own emulator, at one commit, and builds the part
that is needed. It takes 20 minutes or more and half a gigabyte, in `~/.cache/kernel-explorer/rocjitsu`. It needs `git`, `cmake`, `ninja`,
`zstd` and `ld.lld`, and installs nothing.

A run shows what the kernel wrote, how often each instruction ran and with how many of its lanes, how many bytes and 128-byte lines each load
and store touched, and any access outside the buffers. Buffers have a million elements and made-up contents, whole numbers are 64 and others
1.5, unless you say otherwise. **It shows no cycles or times**: AMD writes that rocjitsu's clocked mode "makes no prediction of hardware
latency".

rocjitsu is made for Linux and starts kernels through Linux's driver. [emu/run.cpp](emu/run.cpp) hands the kernel to the emulated card
directly, as rocjitsu's own tests do, and [emu/rocjitsu.patch](emu/rocjitsu.patch) is what it took to build on a Mac.

| Checked | How | Result |
| --- | --- | --- |
| Arithmetic | [emu/audit.py](emu/audit.py): 163 expressions of whole numbers, floats and doubles, each on vector and on scalar registers, against this Mac's processor, bit by bit | the same, all 326 on all five chips. They use 197 to 231 different instructions a chip |
| Kernels | saxpy, histogram and matrix multiply against the same sums in Python; grids with part groups, scratch memory, barriers and pointers to each kind of memory | right on all five chips |
| Counts | instructions, lanes, bytes and lines that can be worked out on paper | right |

**Not checked:** against a real AMD card, since there is none. Matrix (MFMA), packed, 8-bit float, image and most atomic instructions aren't in the
audit, and a run names the ones it used that aren't. The compilers for the card and for the Mac are the same Clang, so a mistake that Clang makes on
both would go unseen.

### Wave by wave

![Each wave's instructions in order; the chosen wait and the load it waits for](../docs/amd-waves.jpg)

    python3 explorer.py amd kernel.cl --waves                 # every wave, and which took the same path
    python3 explorer.py amd kernel.cl --wave 3 --from 40      # one wave's instructions in order
    python3 explorer.py amd ui_output_agent_…/ --waves        # a recording made on a card, with real cycles

The Waves tab draws each wave as a row, coloured by what it was doing or by the lanes that were on. Beside it are the chosen wave's
instructions in order: its lanes, the addresses it used, and for each wait instruction the earlier steps it holds the wave for and where
their result is first used. That is followed along the path the wave really took, so in a loop it names this turn's load. A barrier names the
waves it meets.

From the emulator this is an **order of steps, not time**: the page and `--json` have no cycles, and nothing is said of the order between
waves. An instruction that a wait names may in truth have been done long before. Times come only from a card. For those, give the
`ui_output_…` folder that `rocprofv3 --att` writes: its waves have the shader clock cycles of each instruction, and no lanes or addresses.
AMD publishes no such recording, so that reader has only been tried on one made up from the code that writes them
(`rocprofiler-sdk/source/lib/att-tool/wave.cpp`).

### Memory map

![Which wave wrote which bytes of a buffer: every line is shared by two waves](../docs/amd-memory.jpg)

    python3 explorer.py amd kernel.cl --memory --buffer C

For each memory instruction: how far apart neighbouring lanes are, how many 128-byte lines it touches each time and the fewest that could hold
those bytes, and how far it moves on the next time. For each buffer: the lines that more than one wave touched, those that one writes and
another uses, and whether they are the same bytes or only neighbours on a line. The picture is the buffer against the waves. In the one
above, each wave writes four pieces of 64 bytes, so every line of `C` is written by two waves.

128 bytes is the line of the level-2 cache; some chips have shorter lines nearer the wave. Whether an access would hit
a cache is the next section.

One run writes down at most a million instructions and two million addresses, and says so when it stops there. An emulator that was built
before this needs `python3 explorer.py amd-setup` once more, which rebuilds only the part that changed.

### Caches

![Histogram's keys crowd each other out of the first-level cache; how much depends on the order of the waves](../docs/amd-caches.jpg)

    python3 explorer.py amd kernel.cl --cache                      # each level, source line and buffer
    python3 explorer.py amd kernel.cl --cache --order through      # the details in another order

Which level answers each request, and why the ones that missed did: the first time, too big, or badly placed (a cache of the same size that
could put any line anywhere would have kept it). The page also shows how often each set was asked, what each buffer kept in the cache as the
run went on, and what is known of the level itself, with sources.

**All of this is modelled.** The addresses are the emulator's, the caches are described in `chips/ID.json` under `memory`, and
[cache/model.py](../cache/model.py), which every chip shares, does the counting. [amdcache.py](amdcache.py) adds what is AMD's: lanes that
touch the same line are one request, scalar loads have their own cache, atomics are done in the level-2 cache, and local memory has none.

Nobody outside AMD knows the order in which waves reach a cache, so the kernel goes through in four: waves taking turns, one wave at a time,
mixed at random, and packed onto as few compute units as they fit on. Each hit rate comes with its lowest and highest over the four. Where
those are far apart, the range is the answer. What else is left out (prefetching, time, where a card would put the buffers, how it picks a
set) is listed with every result, as is each value that had to be assumed because no source gives it.

### Issue

![Which slot each instruction takes, the way of one through the compute unit, and why two vector instructions couldn't be one](../docs/amd-issue.jpg)

    python3 explorer.py amd kernel.cl --chip gfx1100 --issue

A SIMD can send several instructions in one turn, if they come from different waves and go to different slots: vector, scalar, vector memory,
local memory, branch. The Issue tab counts how often a kernel needs each slot, each instruction once or along a run in the emulator. The slot
that is needed most sets how many instructions a turn many waves can reach together. Choose an instruction to see its way from fetch to
finish, or a part to see what is known of it. The parts and rules are the `pipeline` list of `chips/ID.json`
([core/FORMAT.md](../core/FORMAT.md)), and `python3 core/check.py` checks them.

RDNA can put two vector operations into one instruction (VOPD). For every two vector instructions in a row, [amdpipe.py](amdpipe.py) asks
Clang's assembler whether they could have been one, and shows what it has against it: the same register bank, two constants, an operation
that pairs don't have. MI300 and MI350 sometimes send two at once as well. AMD doesn't say when, so no pair is named there.

There are no times in this. It gives the fewest turns a kernel needs, not how many it takes.

### Other languages

[amdobj.py](amdobj.py) reads a finished code object, so the text commands work for any language; the page takes OpenCL C and HIP only. What it
reads, builds and can't: [docs/PERF_AMD.md](../docs/PERF_AMD.md#any-language). Where a file has no types, say them:
`--input arg0=f32:4096`. The same kernel in OpenCL C, C++, Rust, MLIR and LLVM IR gives the same bytes in `tests/test_objects.py`. A kernel
that multiplies and adds can differ in the last bit, because C may fuse the two and the others don't.

## Compiler steps

![The final machine IR of a kernel, and the list of every form](../docs/amd-steps.jpg)

Thirteen forms, each whole: source, preprocessed source, syntax tree, LLVM IR (as written, optimised, ready for instructions), machine IR
(instructions chosen, scheduled, registers given, final), assembly, bytes and kernel descriptor, and about 300 passes with what each changed.
`amdlower.py` makes the document and `lower.py` is how the shared `lower` command finds it.

The final forms come from the build with debug information, whose places become the links to your lines. The passes come from a second build
without it, so that two of them compare cleanly. When the two builds end in different code, the document says so.

Not shown, with the reason in the document: the selection DAG (Homebrew's LLVM is built without that printout), AMD's device library, the
linked code object, and anything below the instructions.

## Instruction data

[isa/facts.json](isa/facts.json) has every instruction LLVM knows for the five chips: its encodings, an example of each with its bytes, its
older names, and LLVM's modelled latency: in cycles on RDNA, and in passes of 4 cycles on CDNA, as LLVM's own table has them. [isa/build.py](isa/build.py) makes it in a few minutes without downloading anything. The names come
from the assembler and, separately, the disassembler, and a test assembles every example again and compares the bytes. Names that no operands
were found for are listed as `unreached`. There are no descriptions: those are in AMD's ISA documents, which aren't copied here.

## Facts about the chips

`chips/gfx90a.json` and the four others hold what is known of each chip's parts: compute units, registers, caches, wait counters and
latencies. Every fact has a source and says whether it is documented by AMD, modelled by LLVM or not known. Where two sources disagree, both
are there. `amd/tests/test_chips.py` checks them against the compiler where it can.

## Tests

    python3 -m unittest amd/tests/test_explorer.py                # under a minute
    python3 -m unittest amd/tests/test_emulator.py                # about a minute; skips the runs when the emulator isn't set up
    python3 -m unittest amd/tests/test_trace.py                   # step by step and the memory map, half a minute
    python3 -m unittest amd/tests/test_caches.py                  # the caches, against cases worked out by hand
    python3 -m unittest amd/tests/test_pipe.py                    # issue slots, units and pairs, against the assembler and Clang
    python3 -m unittest amd/tests/test_chips.py                   # the chip facts
    python3 amd/emu/audit.py                                      # the whole audit, half a minute (--save rewrites audit.json)
    python3 -m unittest perf/backends/amd/tests/test_amd.py       # why a kernel is slow: docs/PERF_AMD.md
