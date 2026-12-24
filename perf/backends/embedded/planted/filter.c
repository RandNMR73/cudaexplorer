//@ n = 8192
//@ out = 1
#include <stddef.h>
#include <stdint.h>

// The numbers are random, so the branch can't be guessed. The volatile keeps the compiler from removing it.
void kernel(size_t n, const uint32_t *restrict x, uint32_t *restrict out) {
  volatile uint32_t odd = 0;
  for (size_t i = 0; i < n; i++)
    if (x[i] & 1) odd += x[i];
  out[0] = odd;
}
