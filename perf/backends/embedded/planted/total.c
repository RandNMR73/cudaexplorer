//@ n = 4096
//@ out = 1
//@ tolerance = 1e-4
#include <stddef.h>
#include <stdint.h>

// Every addition waits for the last one.
void kernel(size_t n, const float *restrict x, float *restrict out) {
  float s = 0;
  for (size_t i = 0; i < n; i++) s += x[i];
  out[0] = s;
}
