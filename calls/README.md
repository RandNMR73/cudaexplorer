# calls: run any C or C++ function

The explorers use this to call a function they know nothing about. It reads the parameters from the compiler's debug information, makes up what the file doesn't
give, and says so in one sentence:

    rms, line 12. Made up: len = 256, x[256]. 1 KB of data.

## Use

```python
import callplan
target = {"command": [clang and every fixed flag, for one language], "key": "anything hashable that says which target", "small": 32 << 10}
p = callplan.plan(source, target, lang="c", function=None)       # or raises Refused, Choose (names) or Broken (problems, by line)
now = callplan.sized(p, p["n"])                                  # lengths and numbers for one size; now["says"] is the sentence
callplan.adapter(p, lang)                                        # the C that fills, calls and writes down; it includes the source
left = callplan.mac(p, callplan.packed(p, now), "target")        # what the function leaves on this Mac, or raises Refused
callplan.compare(p, left, other)                                 # two of those, number by number
callplan.public(p)                                               # the parts of a plan that go into JSON
```

Build `p["source"]`, not the text you passed in: `static` and `inline` are blanked on the chosen function, so that it is built by itself. No line or column moves.
`p["symbol"]` is its name in the object file.

## How a value is chosen

1. A `//@ name = value` line wins: `//@ n = 256`, `//@ x = n + 16`, `//@ gain = 0.5`.
2. A whole number that bounds a loop, or is called `n`, is a size: 256, or 16 each when there are two, 8 when there are more. It is halved until the data fits `small`.
3. Other numbers are 3 or 1.5. Values in buffers are 0 to 63, or 0.5 to 1.5. Text is letters with a 0 at the end. A list or a tree is linked up.
4. A buffer is as long as the function needs: it runs once on this Mac, in the sandbox, with every load and store watched. When that can't work (code that writes to a
   chip's registers), the length is a guess, and the sentence says so.

It doesn't take: a function that is given another function, a member of a class, a template nothing uses, numbers over 64 bits.

## To run on something else

`em.h` is what the adapter calls and `shared.h` does most of it. A new place to run gives `em_room()` (memory for a buffer) and `em_out()` (where results go), calls
`em_setup()`, `em_target()` and `em_dump()`, and reads the numbers from `packed()` first. `mac.c` and `embedded/runtime/harness.c` are the two there are.

Tests: `python3 calls/tests/test_calls.py`.
