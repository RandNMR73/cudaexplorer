// Six independent sums at once, so that a thread rarely waits for its own last result.
#include "kernel.h"
INPUT(float, x, 256);
OUTPUT(float, y, 256);

KERNEL(polynomial) {
  float v = x[ID], a = v, b = v + 1, c = v + 2, d = v + 3, e = v + 4, f = v + 5;
#pragma clang loop unroll(full)
  for (int k = 0; k < 24; k++) {
    a = a * 0.5f + v;
    b = b * 0.5f + v;
    c = c * 0.5f + v;
    d = d * 0.5f + v;
    e = e * 0.5f + v;
    f = f * 0.5f + v;
  }
  y[ID] = a + b + c + d + e + f;
}
LAUNCH(polynomial, 16, 16);
