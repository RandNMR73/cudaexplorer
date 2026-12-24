//@ n = 256
#include <stddef.h>
#include <stdint.h>

// 0.75 is a double, and this core's float unit does 32-bit numbers only.
void kernel(size_t n, const float *restrict x, float *restrict y) {
  for (size_t i = 0; i < n; i++) y[i] = x[i] * 0.75 + 0.5;
}
