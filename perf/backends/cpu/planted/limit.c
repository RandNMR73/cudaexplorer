/* Limits every value to a range. The compiler can't tell that the range isn't inside the array. */
#include <stddef.h>
void limit(float *v, const float *lowest, const float *highest, size_t n) {
  for (size_t i = 0; i < n; i++) {
    float x = v[i];
    x = x * 0.5f + 0.25f;
    x = x < *lowest ? *lowest : x;
    x = x > *highest ? *highest : x;
    v[i] = x;
  }
}
