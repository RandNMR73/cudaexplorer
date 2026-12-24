//@ n = 65536
//@ table = 16*n
//@ out = 1
#include <stddef.h>
#include <stdint.h>

// The same number of steps in the first 4 KB. A different table layout, so its result differs on purpose.
void kernel(size_t n, const uint32_t *restrict table, uint32_t *restrict out) {
  uint32_t at = 0, sum = 0;
  for (size_t i = 0; i < n; i++) {
    at = (at * 1664525u + 1013904223u + table[at & 1023]);
    sum += at;
  }
  out[0] = sum;
}
