/* Where a card is after a deck was shuffled the same way many times. */
#include <stdint.h>
#include <stdio.h>
enum { BITS = 17, CARDS = 1 << BITS, TIMES = 1 << 26 };
static uint32_t next[CARDS] __attribute__((aligned(16384)));
static uint32_t order[CARDS];
/* visits every number below 2^bits once, in no order */
static uint32_t mix(uint32_t x, int bits) {
  const uint32_t mask = (1u << bits) - 1;
  x = x * 2654435761u & mask; x ^= x >> (bits / 2); x = x * 1597334677u & mask; x ^= x >> (bits / 2);
  return x * 2246822519u & mask;
}
__attribute__((noinline)) static uint32_t follow(uint32_t card, long times) {
  while (times--) card = next[card];
  return card;
}
int main(void) {
  for (uint32_t i = 0; i < CARDS; i++) order[i] = mix(i, BITS);
  for (uint32_t i = 0; i < CARDS; i++) next[order[i]] = order[(i + 1) % CARDS];
  printf("%u\n", follow(order[5], TIMES));
}
