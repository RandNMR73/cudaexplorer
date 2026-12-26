/* The height of a curve at many places. */
#include <stddef.h>
void curve(float *restrict out, const float *restrict x, float a, float b, float c, float d, float e, size_t n) {
  for (size_t i = 0; i < n; i++) out[i] = (((((a * x[i] + b) * x[i] + c) * x[i] + d) * x[i] + e) * x[i] + a) * x[i] + b;
}
