//@ n = 256
#include <stddef.h>
#include <stdint.h>

void kernel(size_t n, const float *restrict x, float *restrict y) {
  for (size_t i = 0; i < n; i++) y[i] = x[i] * 0.75f + 0.5f;
}
