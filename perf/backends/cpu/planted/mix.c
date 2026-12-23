/* Turns two channels into brightness and difference. */
#include <stddef.h>
void mix(float *restrict sum, float *restrict difference, const float *restrict left, const float *restrict right, size_t n) {
  for (size_t i = 0; i < n; i++) {
    float l = left[i] * 0.7f + 0.1f, r = right[i] * 0.9f + 0.2f;
    sum[i] = l * l + r * r;
    difference[i] = l * 0.5f - r * 0.25f;
  }
}
