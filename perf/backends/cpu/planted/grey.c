/* Turns red, green and blue into grey. */
#include <stddef.h>
#include <stdint.h>
void grey(uint8_t *restrict out, const uint8_t *restrict red, const uint8_t *restrict green, const uint8_t *restrict blue, size_t n) {
  for (size_t i = 0; i < n; i++) out[i] = (uint8_t)((77 * red[i] + 150 * green[i] + 29 * blue[i] + 128) >> 8);
}
