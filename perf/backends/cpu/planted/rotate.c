/* Turns points about the origin. */
#include <stddef.h>
void rotate(float *restrict x, float *restrict y, float cosine, float sine, size_t n) {
  for (size_t i = 0; i < n; i++) {
    const float a = x[i], b = y[i];
    x[i] = a * cosine - b * sine;
    y[i] = a * sine + b * cosine;
  }
}
