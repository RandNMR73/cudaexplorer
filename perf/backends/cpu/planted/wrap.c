/* Where each step lands on a ring. */
#include <stddef.h>
#include <stdint.h>
void wrap(uint16_t *restrict place, const uint16_t *restrict steps, uint32_t ring, size_t n) {
  for (size_t i = 0; i < n; i++)
    place[i] = (uint16_t)(steps[i] % ring);
}
