# AMD GPU explorer

An OpenCL C or HIP kernel beside its AMD assembly, linked by line, with the registers it needs, how many waves fit on a SIMD, and what each
wait instruction waits for. For MI200, MI300 and MI350 (CDNA 2, 3 and 4), RX 7900 (RDNA 3) and RX 9070 (RDNA 4).

    python3 explorer.py                                             # http://127.0.0.1:8770/amd/
    python3 explorer.py open amd/examples/saxpy.hip                 # a file of yours
    python3 explorer.py amd amd/examples/many_registers.cl          # the same as text (--chip, --asm, --json)
    python3 explorer.py lower amd/examples/saxpy.cl --list          # every form it takes on the way to the bytes (--form mir-final)

![A kernel, its assembly, its registers and how many waves fit](../docs/amd-registers.jpg)

It needs Homebrew's `llvm` and nothing of ROCm. **Nothing runs here**: there is no AMD card and no emulator, so there are no times.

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
older names, and LLVM's modelled latency. [isa/build.py](isa/build.py) makes it in a few minutes without downloading anything. The names come
from the assembler and, separately, the disassembler, and a test assembles every example again and compares the bytes. Names that no operands
were found for are listed as `unreached`. There are no descriptions: those are in AMD's ISA documents, which aren't copied here.

## Tests

    python3 -m unittest amd/tests/test_explorer.py                # under a minute
    python3 -m unittest perf/backends/amd/tests/test_amd.py       # why a kernel is slow: docs/PERF_AMD.md
