#include <stddef.h>
//@ n = 256
//@ a = n*n
//@ b = n*n
//@ c = n*n
enum { B = 32 };
void kernel(size_t n, const float *restrict a, const float *restrict b, float *restrict c) {
  for (size_t ii = 0; ii < n; ii += B)
    for (size_t kk = 0; kk < n; kk += B)
      for (size_t jj = 0; jj < n; jj += B)
        for (size_t i = ii; i < ii + B; i++)
          for (size_t k = kk; k < kk + B; k++) {
            float x = a[i * n + k];
            for (size_t j = jj; j < jj + B; j++) c[i * n + j] += x * b[k * n + j];
          }
}
