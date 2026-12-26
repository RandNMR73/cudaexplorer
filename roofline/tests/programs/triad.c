#include <stddef.h>
//@ n = 4000000
void kernel(size_t n, float *restrict a, const float *restrict b, const float *restrict c, float s) {
  for (size_t i = 0; i < n; i++) a[i] = b[i] + s * c[i];
}
