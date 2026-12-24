/* One number for a whole series, in which the order counts. */
#include <stddef.h>
#include <stdint.h>
uint64_t series(const uint64_t *in, uint64_t factor, size_t n) {
  uint64_t h = 1;
  for (size_t i = 0; i < n; i++) h = h * factor + in[i];
  return h;
}
