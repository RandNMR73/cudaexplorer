//@ n = 256
//@ d = 1
// Scale by a number known only when it runs. The Cortex-M0+ has no divide instruction.
#include <stddef.h>
#include <stdint.h>

void kernel(size_t n, const uint32_t *restrict x, const uint32_t *restrict d, uint32_t *restrict y) {
  uint32_t by = d[0] + 1;
  for (size_t i = 0; i < n; i++) y[i] = (x[i] << 12) / by;
}
