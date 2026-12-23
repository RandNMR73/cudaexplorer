// dot: a sum the compiler may not reorder.
// Floating-point addition isn't associative, so at -O3 this loop stays
// scalar and waits for its own last result. Add -ffast-math to the
// flags and compare the cycles and the difference from the reference.
//@ n = 4096
//@ out = 1
//@ flops = 2*n
//@ tolerance = 1e-4

#include <stddef.h>

void kernel(size_t n, const float *restrict x, const float *restrict y, float *restrict out) {
  float s = 0;
  for (size_t i = 0; i < n; i++)
    s += x[i] * y[i];
  out[0] = s;
}

// Checked against this: the same sum in double precision.
void reference(size_t n, const float *restrict x, const float *restrict y, float *restrict out) {
  double s = 0;
  for (size_t i = 0; i < n; i++)
    s += (double)x[i] * y[i];
  out[0] = (float)s;
}
