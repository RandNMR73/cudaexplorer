/* Scrambles a row of numbers, each on its own. */
#include <stddef.h>
#include <stdint.h>
void mixhash(uint32_t *restrict out, const uint32_t *restrict in, size_t n) {
  for (size_t i = 0; i < n; i++) {
    uint32_t x = in[i];
    x ^= x >> 16; x *= 0x85ebca6bu;
    x ^= x >> 13; x *= 0xc2b2ae35u;
    out[i] = x ^ x >> 16;
  }
}
