// Every number read is on another cache line, and nothing is read twice.
#include "kernel.h"
INPUT(uint32_t, table, 65536);
OUTPUT(uint32_t, total, 16);

KERNEL(column) {
  uint32_t sum = 0;
  for (uint32_t k = 0; k < 64; k++) {
    sum += table[(k * 16 + ID) * 64];
  }
  total[ID] = sum;
}
LAUNCH(column, 1, 16);
