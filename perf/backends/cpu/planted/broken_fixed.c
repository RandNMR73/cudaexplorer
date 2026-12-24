/* The place of the first reading that isn't a number, or -1. */
#include <stddef.h>
long broken(const float *readings, size_t n) {
  size_t i = 0;
  for (; i + 64 <= n; i += 64) {
    int any = 0;
    for (int k = 0; k < 64; k++) any |= readings[i + k] != readings[i + k];
    if (any) break;
  }
  for (; i < n; i++)
    if (readings[i] != readings[i]) return (long)i;
  return -1;
}
