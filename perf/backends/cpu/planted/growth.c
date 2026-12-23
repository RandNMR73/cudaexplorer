/* What one unit grows to after all these yearly rates. */
#include <stddef.h>
float growth(const float *rates, size_t years) {
  float worth = 1;
  for (size_t i = 0; i < years; i++) worth *= 1 + rates[i] * 0.001f;
  return worth;
}
