//@ n = 512
//@ out = 1
// A 64-bit sum of squares. 64-bit maths takes several instructions on a 32-bit core.
#include <stddef.h>
#include <stdint.h>

void kernel(size_t n, const int32_t *restrict x, int64_t *restrict out) {
  int64_t sum = 0;
  for (size_t i = 0; i < n; i++) sum += (int64_t)x[i] * x[i];
  out[0] = sum;
}
