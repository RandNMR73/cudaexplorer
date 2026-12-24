//@ n = 4096
//@ out = 1
//@ tolerance = 1e-4
#include <stddef.h>
#include <stdint.h>

// Sixteen sums side by side.
void kernel(size_t n, const float *restrict x, float *restrict out) {
  float s[16] = {0};
  size_t i = 0;
  for (; i + 16 <= n; i += 16)
    for (size_t k = 0; k < 16; k++) s[k] += x[i + k];
  float t = 0;
  for (size_t k = 0; k < 16; k++) t += s[k];
  for (; i < n; i++) t += x[i];
  out[0] = t;
}
