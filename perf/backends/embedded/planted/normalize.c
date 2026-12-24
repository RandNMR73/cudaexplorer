//@ n = 256
//@ by = 1
#include <stddef.h>
#include <stdint.h>

void kernel(size_t n, const uint32_t *restrict x, const uint32_t *restrict by, uint32_t *restrict y) {
  uint32_t d = by[0] + 1;
  for (size_t i = 0; i < n; i++) y[i] = (x[i] << 8) / d;
}
