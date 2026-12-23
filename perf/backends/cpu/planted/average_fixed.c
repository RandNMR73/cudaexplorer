/* The mean of an array. */
#include <stddef.h>
float average(const float *values, size_t count) {
  float t[32] = {0}, total = 0;
  size_t i = 0;
  for (; i + 32 <= count; i += 32)
    for (int k = 0; k < 32; k++) t[k] += values[i + k];
  for (; i < count; i++) total += values[i];
  for (int k = 0; k < 32; k++) total += t[k];
  return total / (float)count;
}
