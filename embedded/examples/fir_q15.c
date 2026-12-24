//@ n = 256
//@ x = n + 16
//@ h = 16
// The same filter in 16-bit fixed point: whole numbers only, so every core here does it in hardware.
#include <stddef.h>
#include <stdint.h>

void kernel(size_t n, const int16_t *restrict x, const int16_t *restrict h, int32_t *restrict y) {
  for (size_t i = 0; i < n; i++) {
    int32_t sum = 0;
    for (size_t k = 0; k < 16; k++) sum += (int32_t)x[i + k] * h[k];
    y[i] = sum;
  }
}
