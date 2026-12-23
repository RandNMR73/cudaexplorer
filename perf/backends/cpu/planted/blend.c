/* Mixes one signal into another. */
#include <stddef.h>
void blend(float *restrict into, const float *restrict from, float amount, size_t n) {
  for (size_t i = 0; i < n; i++)
    into[i] += amount * from[i];
}
