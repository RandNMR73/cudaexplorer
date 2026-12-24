/* The place of the first reading that isn't a number, or -1. */
#include <stddef.h>
long broken(const float *readings, size_t n) {
  for (size_t i = 0; i < n; i++)
    if (readings[i] != readings[i]) return (long)i;
  return -1;
}
