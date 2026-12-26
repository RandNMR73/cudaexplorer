#include <stddef.h>
//@ n = 4096
void kernel(size_t n, const float *restrict x, float *restrict y) {
#pragma clang loop vectorize(enable) interleave_count(8)
  for (size_t i = 0; i < n; i++) {
    float t = x[i], p = 0.5f;
    for (int d = 0; d < 16; d++) p = p + t * 0.25f;
    y[i] = p;
  }
}
