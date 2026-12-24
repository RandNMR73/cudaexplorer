/* A file with no kernel of the explorer's kind: a function that returns something and calls its size `count`. */
#include <stddef.h>
struct point { float x, y, z, mass, age, heat, charge, spin; };
float total_mass(const float *points, size_t count) {
  float sum = 0;
  for (size_t i = 0; i < count / 8; i++) sum += ((const struct point *)points)[i].mass;
  return sum;
}
