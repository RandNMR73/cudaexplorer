/* Converts readings from one unit to another. */
#include <stddef.h>
void scale(double *restrict out, const double *restrict in, double from, double to, size_t n) {
  for (size_t i = 0; i < n; i++)
    out[i] = in[i] / from / to;
}
