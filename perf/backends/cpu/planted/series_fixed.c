/* One number for a whole series, in which the order counts. */
#include <stddef.h>
#include <stdint.h>
uint64_t series(const uint64_t *in, uint64_t factor, size_t n) {
  uint64_t h = 1;
  const uint64_t f2 = factor * factor, f3 = f2 * factor, f4 = f2 * f2, f5 = f4 * factor, f6 = f4 * f2, f7 = f4 * f3, f8 = f4 * f4;
  size_t i = 0;
  for (; i + 8 <= n; i += 8)
    h = h * f8 + ((in[i] * f7 + in[i + 1] * f6 + in[i + 2] * f5 + in[i + 3] * f4) + (in[i + 4] * f3 + in[i + 5] * f2 + in[i + 6] * factor + in[i + 7]));
  for (; i < n; i++) h = h * factor + in[i];
  return h;
}
