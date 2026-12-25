#include <stddef.h>
//@ n = 4096
void kernel(size_t n, const float *restrict x, float *restrict out) {
  float s = 0.0f;
  for (size_t i = 0; i < n; i++) s += x[i];
  out[0] = s;
}
//@ out = 1
