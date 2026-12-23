/* A rolling hash of some bytes. */
#include <stddef.h>
#include <stdint.h>
uint32_t checksum(const uint8_t *data, size_t length) {
  uint32_t h = 17;
  size_t i = 0;
  const uint32_t p2 = 31 * 31, p3 = p2 * 31, p4 = p3 * 31, p5 = p4 * 31, p6 = p5 * 31, p7 = p6 * 31, p8 = p7 * 31;
  for (; i + 8 <= length; i += 8)
    h = h * p8 + (data[i] * p7 + data[i + 1] * p6 + data[i + 2] * p5 + data[i + 3] * p4 + data[i + 4] * p3 + data[i + 5] * p2 + data[i + 6] * 31u + data[i + 7]);
  for (; i < length; i++) h = h * 31 + data[i];
  return h;
}
