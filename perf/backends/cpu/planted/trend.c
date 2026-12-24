/* The total of a row, and each value's place between two curves. */
#include <stddef.h>
double trend(double *restrict out, const double *restrict in, double low, double high, size_t n) {
  double total = 0;
  for (size_t i = 0; i < n; i++) total += in[i];
  for (size_t i = 0; i < n; i++) out[i] = (in[i] / low + 1) / high;
  return total;
}
