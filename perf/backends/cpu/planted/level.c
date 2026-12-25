/* Bends every sample along a curve. */
#include <stddef.h>
void level(float *restrict out, const float *restrict in, size_t n) {
#pragma clang fp contract(off)
#pragma clang loop interleave_count(1)
  for (size_t i = 0; i < n; i++) {
    float x = in[i], a = x * 0.5f, b = x + 0.75f, c = a * b, d = a + b, e = c * d, f = c + d;
    out[i] = (e * f + (e + f)) * (a + e) + b * f;
  }
}
