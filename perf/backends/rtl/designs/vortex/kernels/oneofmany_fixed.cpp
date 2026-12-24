// oneofmany.cpp with its work given to a quarter as many warps, every thread of them busy.
#include "kernel.h"
INPUT(uint32_t, x, 64);
OUTPUT(uint32_t, y, 64);

KERNEL(oneofmany) {
  uint32_t v = x[ID], a = v, b = v + 1, c = v + 2, d = v + 3;
  if (THREAD / 4 == 0) {
#pragma clang loop unroll(full)
    for (int k = 0; k < 64; k++) {
      a = (a ^ v) + 5;
      b = (b ^ v) + 5;
      c = (c ^ v) + 5;
      d = (d ^ v) + 5;
    }
  }
  y[ID] = a + b + c + d;
}
LAUNCH(oneofmany, 4, 16);
