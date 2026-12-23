/* The mean of an array. */
#include <stddef.h>
float average(const float *values, size_t count) {
  float total = 0;
  for (size_t i = 0; i < count; i++)
    total += values[i];
  return total / (float)count;
}
