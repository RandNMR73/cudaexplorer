/* The total of a row, and each value's place between two curves. */
#include <stddef.h>
double trend(double *restrict out, const double *restrict in, double low, double high, size_t n) {
  double total = 0;
  double part[16] = {0};
  size_t k = 0;
  for (; k + 16 <= n; k += 16)
    for (int j = 0; j < 16; j++) part[j] += in[k + j];
  for (; k < n; k++) total += in[k];
  for (int j = 0; j < 16; j++) total += part[j];
  for (size_t i = 0; i < n; i++) out[i] = (in[i] / low + 1) / high;
  return total;
}
