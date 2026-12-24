// As many numbers as column.cpp, but each thread's are side by side, 16 to a cache line.
#include "kernel.h"
INPUT(uint32_t, table, 65536);
OUTPUT(uint32_t, total, 16);

KERNEL(column) {
  uint32_t sum = 0;
  for (uint32_t k = 0; k < 64; k++) {
    sum += table[ID * 64 + k];
  }
  total[ID] = sum;
}
LAUNCH(column, 1, 16);
