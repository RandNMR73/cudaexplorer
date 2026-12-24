# Every form a Tenstorrent program takes

`tt/lower.py` writes the document [`lower/FORMAT.md`](../../lower/FORMAT.md) describes, for three kinds of program.

| Command | What it shows | Where it comes from |
| --- | --- | --- |
| `python3 tt/lower.py tt/examples/square.c` | C, the preprocessed source, the syntax tree, LLVM IR before and after optimization with every pass, machine instructions with every pass, RISC-V assembly, then for each core its final words and the Tensix instructions among them | One build on this computer. The syntax tree is a second run |
| `python3 tt/lower.py KERNEL.cpp --metal` | A tt-metal compute kernel as the unpack, math and pack cores each get it, followed down to where instructions are pushed | tt-metal's own headers, after the preprocessor. Needs `python3 tt/isa/build.py` once |
| `python3 tt/lower.py --published NAME` | `cosh`: TTNN in Python to TTIR. `unary_chain`: four TTNN operations to one D2M kernel. `linear`: TTIR to TTNN. `matmul`: D2M to TTKernel and TTMetal. `tiles_add`: a tt-metal kernel, split by core | Files saved here |

Add `--chip wh` for Wormhole.

**What isn't shown, and why:**

- **One TTNN operation from Python to instructions.** Tenstorrent publishes the levels, but for different programs. They are kept apart here, not joined into a chain that never ran. Building tt-mlir on a Linux machine would give the whole chain.
- **RISC-V code for tt-metal kernels.** That needs Tenstorrent's own GCC.
- **Instructions a `TT_` macro builds while running.** No file holds them.

**Links** come from the compiler's line records. Code from `tensix.h` that ended up inside your function points at the line that called it. The published pages give no locations, so their forms have no links.

The saved files hold text from [tt-mlir](https://github.com/tenstorrent/tt-mlir) and [tt-metal](https://github.com/tenstorrent/tt-metal), © Tenstorrent, under the [Apache License 2.0](https://www.apache.org/licenses/LICENSE-2.0).
Each form's note names its file and commit. `python3 tt/lowered/save.py` writes them again. The tests are in `tt/test_lower.py`.
