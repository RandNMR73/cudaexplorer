// One block has far more to do than the rest, so one warp ends up working alone.
#include "kernel.h"
INPUT(uint32_t, x, 32);
OUTPUT(uint32_t, y, 32);

KERNEL(lastblock) {
  uint32_t v = x[ID], a = v, b = v + 1;
  uint32_t n = BLOCK == 7 ? 512 : 8;
  for (uint32_t k = 0; k < n; k++) {
    a = (a ^ v) + k;
    b = (b + v) ^ k;
    a += b >> 3;
    b += a << 1;
  }
  y[ID] = a + b;
}
LAUNCH(lastblock, 8, 4);
