//@ n = 256
//@ raw = 4*n + 1
// 32-bit numbers that start at an odd address, as in a radio packet. Some cores must read them a byte at a time.
#include <stddef.h>
#include <stdint.h>
#include <string.h>

void kernel(size_t n, const uint8_t *restrict raw, uint32_t *restrict y) {
  for (size_t i = 0; i < n; i++) {
    uint32_t v;
    memcpy(&v, raw + 1 + 4 * i, sizeof v);
    y[i] = v ^ 0x5a5a5a5a;
  }
}
