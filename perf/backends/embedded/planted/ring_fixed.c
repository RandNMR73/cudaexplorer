//@ n = 256
//@ size = 1
#include <stddef.h>
#include <stdint.h>

// Subtract until it fits: x is below 64 and m is at least 1, so few steps are needed.
void kernel(size_t n, const uint32_t *restrict x, const uint32_t *restrict size, uint32_t *restrict y) {
  uint32_t at = 0, m = size[0] + 1;
  for (size_t i = 0; i < n; i++) {
    at += x[i];
    while (at >= m) at -= m;
    y[i] = at;
  }
}
