// count.cpp eight steps at a time.
#include "kernel.h"
INPUT(uint32_t, x, 16);
OUTPUT(uint32_t, y, 16);

KERNEL(count) {
  uint32_t n = 200, a = x[ID];
  while (n) {
    n -= 8;
    __asm__ volatile("" : "+r"(n));
  }
  y[ID] = a + n;
}
LAUNCH(count, 4, 4);
