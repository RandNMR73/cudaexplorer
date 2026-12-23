/* A rolling hash of some bytes. */
#include <stddef.h>
#include <stdint.h>
uint32_t checksum(const uint8_t *data, size_t length) {
  uint32_t h = 17;
  for (size_t i = 0; i < length; i++)
    h = h * 31 + data[i];
  return h;
}
