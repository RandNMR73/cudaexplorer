/* Which bucket each key goes in. */
#include <stddef.h>
#include <stdint.h>
void bucket(uint32_t *restrict out, const uint32_t *restrict keys, uint32_t buckets, size_t n) {
  for (size_t i = 0; i < n; i++)
    out[i] = keys[i] % buckets;
}
