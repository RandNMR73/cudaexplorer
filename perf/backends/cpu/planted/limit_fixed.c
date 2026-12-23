/* Limits every value to a range. */
#include <stddef.h>
void limit(float *v, const float *lowest, const float *highest, size_t n) {
  const float lo = *lowest, hi = *highest;
  for (size_t i = 0; i < n; i++) {
    float x = v[i];
    x = x * 0.5f + 0.25f;
    x = x < lo ? lo : x;
    x = x > hi ? hi : x;
    v[i] = x;
  }
}
