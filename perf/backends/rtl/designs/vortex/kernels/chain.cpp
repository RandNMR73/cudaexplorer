// One long chain, where every step needs the one before it.
#include "kernel.h"
INPUT(float, x, 16);
OUTPUT(float, y, 16);

KERNEL(chain) {
  float v = x[ID], a = v;
#pragma clang loop unroll(full)
  for (int k = 0; k < 96; k++) {
    a = a * 0.5f + v;
  }
  y[ID] = a;
}
LAUNCH(chain, 4, 4);
