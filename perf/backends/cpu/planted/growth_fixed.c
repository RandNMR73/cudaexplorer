/* What one unit grows to after all these yearly rates. */
#include <stddef.h>
float growth(const float *rates, size_t years) {
  float part[32], worth = 1;
  size_t i = 0;
  for (int k = 0; k < 32; k++) part[k] = 1;
  for (; i + 32 <= years; i += 32)
    for (int k = 0; k < 32; k++) part[k] *= 1 + rates[i + k] * 0.001f;
  for (; i < years; i++) worth *= 1 + rates[i] * 0.001f;
  for (int k = 0; k < 32; k++) worth *= part[k];
  return worth;
}
