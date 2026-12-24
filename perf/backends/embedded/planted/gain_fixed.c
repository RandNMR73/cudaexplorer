//@ n = 256
//@ gain = 1
#include <stddef.h>
#include <stdint.h>

// The same in fixed point, two bits after the point.
void kernel(size_t n, const int32_t *restrict x, const int32_t *restrict gain, int32_t *restrict y) {
  int32_t g = gain[0];
  for (size_t i = 0; i < n; i++) y[i] = (x[i] * g) >> 2;
}
