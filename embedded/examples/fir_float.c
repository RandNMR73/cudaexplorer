//@ n = 256
//@ x = n + 16
//@ h = 16
//@ flops = 32*n
// A 16-tap filter in float. A Pico has no floating-point unit, so each * and + there is a call.
#include <stddef.h>

void kernel(size_t n, const float *restrict x, const float *restrict h, float *restrict y) {
  for (size_t i = 0; i < n; i++) {
    float sum = 0.0f;
    for (size_t k = 0; k < 16; k++) sum += x[i + k] * h[k];
    y[i] = sum;
  }
}
