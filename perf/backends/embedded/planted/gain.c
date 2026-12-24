//@ n = 256
//@ gain = 1
#include <stddef.h>
#include <stdint.h>

// Whole samples, but the maths in between is in float.
void kernel(size_t n, const int32_t *restrict x, const int32_t *restrict gain, int32_t *restrict y) {
  float g = (float)gain[0] * 0.25f;
  for (size_t i = 0; i < n; i++) y[i] = (int32_t)((float)x[i] * g);
}
