//@ n = 1024
//@ out = 1
#include <stddef.h>
#include <stdint.h>

// Healthy: whole numbers, aligned, small enough to stay in the flash cache.
void kernel(size_t n, const uint32_t *restrict x, uint32_t *restrict out) {
  uint32_t a = 1, b = 0;
  for (size_t i = 0; i < n; i++) {
    a += x[i];
    b += a;
  }
  out[0] = a ^ b;
}
