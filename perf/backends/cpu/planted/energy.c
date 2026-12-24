/* The energy of a signal around a level. */
#include <stddef.h>
double energy(const double *signal, double level, size_t n) {
  double sum = 0;
  for (size_t i = 0; i < n; i++) sum += (signal[i] - level) * (signal[i] - level);
  return sum;
}
