//@ n = 256
//@ raw = 4*n + 1
#include <stddef.h>
#include <stdint.h>
#include <string.h>

void kernel(size_t n, const uint8_t *restrict raw, uint32_t *restrict y) {
  uint32_t check = 0;
  for (size_t i = 0; i < n; i++) {
    uint32_t v;
    memcpy(&v, raw + 4 * i, sizeof v);
    check += v;
    y[i] = check;
  }
}
