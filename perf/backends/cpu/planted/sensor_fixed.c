/* Turns raw volts into degrees. */
#include <stddef.h>
void sensor(double *restrict degrees, const double *restrict volts, double gain, double zero, double span, size_t n) {
  const double by = 1 / (gain * span), less = zero / span;
  for (size_t i = 0; i < n; i++) degrees[i] = volts[i] * by - less;
}
