# A processor nobody here has

    python3 explorer.py hardware "SiFive P670"                          what is possible for it
    python3 explorer.py why FILE.c:FUNCTION --on model --target sifive-p670

Clang builds the function for that chip, LLVM's `llvm-mca` models its first loop, and QEMU or Bochs runs the build once and counts instructions.
`python3 explorer.py hardware` lists the chips under `model`; they come from [cpu/processors](../cpu/processors/ADDING.md).

**There is no time in the answer.** The cycles are a model of the core alone: every load hits the first cache and every branch is guessed right. Many chips borrow another
chip's timing table, and the answer says whose. A count of instructions says what ran, not how fast. No model was checked against a chip here.

| Option | |
| --- | --- |
| `--set n=4096` | the length of the arrays |
| `--set run=false` | the model alone; starts no emulator |

Causes: `dependency` (each turn waits for the last), `divide`, and `compute` (the core's units are busy). It takes C and C++.
For a time, record a program on the machine itself: [PERF_LINUX.md](PERF_LINUX.md).
