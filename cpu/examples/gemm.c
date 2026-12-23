// gemm: C += A * B for small square matrices, in i-k-j order so the
// inner loop runs along rows and vectorizes. n is the matrix's side.
// Reorder the loops to i-j-k and watch the cycles.
//@ n = 64
//@ A = n*n
//@ B = n*n
//@ C = n*n
//@ flops = 2*n**3

#include <stddef.h>

void kernel(size_t n, const float *restrict A, const float *restrict B, float *restrict C) {
  for (size_t i = 0; i < n; i++)
    for (size_t k = 0; k < n; k++) {
      float a = A[i * n + k];
      for (size_t j = 0; j < n; j++)
        C[i * n + j] += a * B[k * n + j];
    }
}

void reference(size_t n, const float *restrict A, const float *restrict B, float *restrict C) {
  for (size_t i = 0; i < n; i++)
    for (size_t j = 0; j < n; j++) {
      float s = C[i * n + j];
      for (size_t k = 0; k < n; k++)
        s += A[i * n + k] * B[k * n + j];
      C[i * n + j] = s;
    }
}
