/* Which bucket each key goes in. */
#include <stddef.h>
#include <stdint.h>
void bucket(uint32_t *restrict out, const uint32_t *restrict keys, uint32_t buckets, size_t n) {
  const double one_over = 1.0 / buckets;
  for (size_t i = 0; i < n; i++) {
    uint32_t q = (uint32_t)(keys[i] * one_over);
    int64_t r = (int64_t)keys[i] - (int64_t)q * buckets;
    out[i] = (uint32_t)(r < 0 ? r + buckets : r >= buckets ? r - buckets : r);
  }
}
