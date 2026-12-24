// A loop so short that it is mostly its branch.
#include "kernel.h"
INPUT(uint32_t, x, 16);
OUTPUT(uint32_t, y, 16);

KERNEL(count) {
  uint32_t n = 200, a = x[ID];
  while (n) {
    n--;
    __asm__ volatile("" : "+r"(n));
  }
  y[ID] = a + n;
}
LAUNCH(count, 4, 4);
