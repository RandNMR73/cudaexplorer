//@ n = 256
//@ raw = 4*n + 1
#include <stddef.h>
#include <stdint.h>
#include <string.h>

// The caller's buffer is aligned, so say so.
void kernel(size_t n, const uint8_t *restrict raw, uint32_t *restrict y) {
  const uint8_t *from = __builtin_assume_aligned(raw, 4);
  uint32_t check = 0;
  for (size_t i = 0; i < n; i++) {
    uint32_t v;
    memcpy(&v, from + 4 * i, sizeof v);
    check += v;
    y[i] = check;
  }
}
