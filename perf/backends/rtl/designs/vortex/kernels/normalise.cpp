// The same division over and over.
#include "kernel.h"
INPUT(float, x, 256);
OUTPUT(float, y, 256);

KERNEL(normalise) {
  float s = 0, v = x[ID];
#pragma clang loop unroll(full)
  for (int k = 0; k < 8; k++) {
    s += (v + k) / (v + 7.0f);
  }
  y[ID] = s;
}
LAUNCH(normalise, 16, 16);
