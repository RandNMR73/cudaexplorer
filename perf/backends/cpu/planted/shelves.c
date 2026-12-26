/* Follows notes through an archive: each shelf has one note, which names the next shelf. */
#include <stdint.h>
#include <stdio.h>
enum { BITS = 12, SHELVES = 1 << BITS, PAGE = 16384, STEPS = 20000000 };
static char archive[SHELVES][PAGE] __attribute__((aligned(16384)));
/* visits every number below 2^bits once, in no order */
static uint32_t mix(uint32_t x, int bits) {
  const uint32_t mask = (1u << bits) - 1;
  x = x * 2654435761u & mask; x ^= x >> (bits / 2); x = x * 1597334677u & mask; x ^= x >> (bits / 2);
  return x * 2246822519u & mask;
}
static uint32_t *note(uint32_t shelf) { return (uint32_t *)&archive[shelf][shelf * 5 % 256 * 64]; }
__attribute__((noinline)) static uint64_t follow(uint32_t shelf, int steps) {
  uint64_t sum = 0;
  while (steps--) { shelf = *note(shelf); sum += shelf; }
  return sum;
}
int main(void) {
  for (uint32_t i = 0; i < SHELVES; i++) *note(mix(i, BITS)) = mix((i + 1) % SHELVES, BITS);
  printf("%llu\n", (unsigned long long)follow(mix(0, BITS), STEPS));
}
