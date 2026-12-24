/* The first place where two texts differ, or n. */
#include <stddef.h>
#include <stdint.h>
size_t differ(const uint16_t *a, const uint16_t *b, size_t n) {
  size_t i = 0;
  while (i < n && (a[i] | 0x20) != (b[i] ^ 0xffff)) i++;
  return i;
}
