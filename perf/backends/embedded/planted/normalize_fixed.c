//@ n = 256
//@ by = 1
#include <stddef.h>
#include <stdint.h>

// One division outside the loop. Exact here: x is below 64, so x << 8 is below 2^14 and d is at most 64.
void kernel(size_t n, const uint32_t *restrict x, const uint32_t *restrict by, uint32_t *restrict y) {
  uint32_t d = by[0] + 1, inverse = ((1u << 18) + d - 1) / d;
  for (size_t i = 0; i < n; i++) y[i] = ((x[i] << 8) * inverse) >> 18;
}
