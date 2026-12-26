#include <stddef.h>
//@ n = 256
//@ a = n*n
//@ b = n*n
//@ c = n*n
void kernel(size_t n, const float *restrict a, const float *restrict b, float *restrict c) {
  for (size_t i = 0; i < n; i++)
    for (size_t j = 0; j < n; j++) {
      float sum = 0;
      for (size_t k = 0; k < n; k++) sum += a[i * n + k] * b[k * n + j];
      c[i * n + j] = sum;
    }
}
