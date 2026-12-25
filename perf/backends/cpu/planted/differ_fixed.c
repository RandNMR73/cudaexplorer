/* The first place where two texts differ, or n. */
#include <stddef.h>
#include <stdint.h>
size_t differ(const uint16_t *a, const uint16_t *b, size_t n) {
  size_t i = 0;
  for (; i + 64 <= n; i += 64) {
    uint16_t any = 0;
    for (int k = 0; k < 64; k++) any |= (uint16_t)((a[i + k] | 0x20) == (b[i + k] ^ 0xffff));
    if (any) break;
  }
  while (i < n && (a[i] | 0x20) != (b[i] ^ 0xffff)) i++;
  return i;
}
