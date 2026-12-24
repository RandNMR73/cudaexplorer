//@ n = 65536
//@ table = 16*n
//@ out = 1
#include <stddef.h>
#include <stdint.h>

// Each index depends on the last load, in a 4 MB table that no cache here holds.
void kernel(size_t n, const uint32_t *restrict table, uint32_t *restrict out) {
  uint32_t at = 0, sum = 0;
  for (size_t i = 0; i < n; i++) {
    at = (at * 1664525u + 1013904223u + table[at & (16 * n - 1)]);
    sum += at;
  }
  out[0] = sum;
}
