/* Divides every sample by the same number. */
#include <stddef.h>
void scale(double *restrict out, const double *restrict in, double by, size_t n) {
  const double times = 1 / by;
  for (size_t i = 0; i < n; i++)
    out[i] = in[i] * times;
}
