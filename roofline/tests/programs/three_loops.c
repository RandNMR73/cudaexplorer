#include <stddef.h>
//@ n = 1000000
void kernel(size_t n, const double *restrict x, double *restrict y, double *restrict z) {
  for (size_t i = 0; i < n; i++) y[i] = 2.0 * x[i];
  for (size_t i = 0; i < n; i++) {
    double t = x[i], p = 0.5;
    for (int d = 0; d < 16; d++) p = p * t + 0.25;
    z[i] = p;
  }
  for (size_t i = 0; i < n; i++) z[i] = z[i] + y[i];
}
