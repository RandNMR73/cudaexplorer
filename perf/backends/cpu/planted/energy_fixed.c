/* The energy of a signal around a level. */
#include <stddef.h>
double energy(const double *signal, double level, size_t n) {
  double part[16] = {0}, sum = 0;
  size_t i = 0;
  for (; i + 16 <= n; i += 16)
    for (int k = 0; k < 16; k++) part[k] += (signal[i + k] - level) * (signal[i + k] - level);
  for (; i < n; i++) sum += (signal[i] - level) * (signal[i] - level);
  for (int k = 0; k < 16; k++) sum += part[k];
  return sum;
}
