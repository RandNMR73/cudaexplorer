//@ n = 8192
//@ out = 1
#include <stddef.h>
#include <stdint.h>

void kernel(size_t n, const uint32_t *restrict x, uint32_t *restrict out) {
  uint32_t odd = 0;
  for (size_t i = 0; i < n; i++) odd += x[i] & (0u - (x[i] & 1));
  out[0] = odd;
}
