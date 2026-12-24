// chain.cpp with its 96 steps in four shorter chains that don't need each other.
#include "kernel.h"
INPUT(float, x, 16);
OUTPUT(float, y, 16);

KERNEL(chain) {
  float v = x[ID], a = v, b = v + 1, c = v + 2, d = v + 3;
#pragma clang loop unroll(full)
  for (int k = 0; k < 24; k++) {
    a = a * 0.5f + v;
    b = b * 0.5f + v;
    c = c * 0.5f + v;
    d = d * 0.5f + v;
  }
  y[ID] = 0.25f * (a + b + c + d);
}
LAUNCH(chain, 4, 4);
