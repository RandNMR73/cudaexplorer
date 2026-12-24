/* Where each step lands on a ring. */
#include <stddef.h>
#include <stdint.h>
void wrap(uint16_t *restrict place, const uint16_t *restrict steps, uint32_t ring, size_t n) {
  const uint64_t per = 0xffffffffu / ring + 1;
  for (size_t i = 0; i < n; i++) {
    const uint32_t times = (uint32_t)(steps[i] * per >> 32);
    place[i] = (uint16_t)(steps[i] - times * ring);
  }
}
