# CPU explorer

One kernel, built for ARM and x86, with its assembly beside the source, on an Apple silicon Mac.

    python3 explorer.py                 # http://127.0.0.1:8770/cpu/
    python3 explorer.py open saxpy.c    # your own file: .c, .cpp or .py
    python3 explorer.py bench saxpy.c   # the same as text; --metric prints METRIC lines for an experiment log

Everything runs on your computer. No source is sent anywhere.

## Where each number comes from

| Label | Meaning |
| --- | --- |
| Measured | counted by this Mac while the ARM build ran on it (`proc_pid_rusage`: cycles, instructions, time on a core) |
| Translated by Rosetta 2 | counted while Rosetta 2 ran the x86 build. These are this Mac's ARM cycles, **not an x86 chip's** |
| Modelled | computed by llvm-mca from LLVM's table for a named chip, without running anything |

llvm-mca assumes every load hits the first cache and every branch is predicted. LLVM has no table of its own for Apple's cores
and uses the 2013 A7's, and for Zen 5 it uses Zen 4's. The page says so where you choose them.

A run takes 21 samples on a performance core and shows the middle one. When the Mac is busy, a note says how much. Cycles are the
number to compare, since time and clock speed move with the load.

## How x86 runs here

| Option | Runs AVX2 on this Mac | Why, or why not |
| --- | --- | --- |
| **Rosetta 2** (chosen) | yes, with FMA | already on the Mac. No AVX-512: such a build is compiled and modelled but never run |
| QEMU user mode | no | its documentation lists Linux and BSD hosts only |
| Compiler Explorer's public API | yes, on its own servers | sends your source to someone else, so it isn't used |
| Blink | not found in its README, which describes SSE | too little vector support |
| v86 | no | 32-bit x86 only |

## The kernel

Write a function called `kernel` that takes `n`, numbers and pointers. `//@` lines say the rest:

```c
//@ n = 4096
//@ a = 2.5
//@ A = n*n          (a buffer's length, n unless you say)
//@ flops = 2*n      (adds the floating-point rates)
void kernel(size_t n, float a, const float *restrict x, float *restrict y) { … }
void reference(…)    // optional: the output is checked against it
```

Kernels run in a macOS sandbox: no network, no reading under `/Users`, and writing only to a temporary folder.

### Python

```python
#@ n = 4096
#@ a = 2.5
#@ x: f32[n]
#@ out y: f32[n]
def kernel(n, a, x, y): ...
```

Buffers arrive as `array.array`, filled with the same numbers as in C. The listing is the interpreter's bytecode. After a run,
**Interpreter** shows how often each instruction ran and which faster form Python (3.11 or later) rewrote it into. Garbage
collection is off while timing, as in `timeit`.

The x86 side needs a Python that has an x86 half, such as python.org's or Apple's; Homebrew's is ARM only. The explorer starts
with one Python that has both, so the two sides differ only in the processor. A NumPy built for ARM only can't load there, and the
page says so. Pythons under your home folder are left out, because the sandbox can't read them.

**Processor instructions**, above a listing, shows what the processor ran under each bytecode instruction. Python makes no machine code
from your source: these are the interpreter's own instructions, and those of the C functions it calls, NumPy's included. They are
recorded one at a time (`cpu/pystep.c`) during one call at n = 32 or less, after 200 calls that let Python settle on its faster forms. So
they are what ran, and not a speed. The same as text, with `--brief` for the counts alone:

    python3 explorer.py asm saxpy.py --python 3.14
    python3 explorer.py asm saxpy.py --x86          # as x86, before Rosetta 2 translates it

The recorder finds each bytecode instruction by itself, then compares every count with Python's own. If one differs, the page says so.
When C code calls back into Python (a `key=` function, a generator), the C instructions after the callback returns are listed under
the callback's last instruction. macOS doesn't allow recording in Apple's own Python on ARM.

There is no pipeline model for Python: the loop runs inside the interpreter or NumPy, not in code made from your source.

## Files

| File | What it does |
| --- | --- |
| `cpu/core.py`, `cpu/harness.h` | compile, read the assembly, model, run (C and C++) |
| `cpu/pycore.py`, `cpu/pyharness.py` | the same questions for Python |
| `cpu/pystep.c` | records every processor instruction of one call |
| `cpu/server.py`, `cpu/cli.py` | the local server and the command line |
| `cpu/web/shell.js`, `shell.css` | what the CPU and Tenstorrent pages share |
| `explorer_tests/test_explorers.py` | tests, about a minute: `python3 -m unittest explorer_tests/test_explorers.py` |

The server listens on 127.0.0.1 only and takes a call only with the key in its own page.
