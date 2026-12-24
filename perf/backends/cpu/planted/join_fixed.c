/* Adds up the amount that belongs to each order. */
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
enum { BITS = 23, N = 1 << BITS };
/* visits every number below 2^bits once, in no order */
static uint32_t mix(uint32_t x, int bits) {
  const uint32_t mask = (1u << bits) - 1;
  x = x * 2654435761u & mask; x ^= x >> (bits / 2); x = x * 1597334677u & mask; x ^= x >> (bits / 2);
  return x * 2246822519u & mask;
}
__attribute__((noinline)) static long total(const long *amount, const uint32_t *which) {
  long sum = 0;
  for (int i = 0; i < N; i++) sum += amount[which[i]];
  return sum;
}
int main(void) {
  long *amount = malloc(N * sizeof *amount);
  uint32_t *which = malloc(N * sizeof *which);
  uint32_t odd = 0;
  for (int i = 0; i < N; i++) { amount[i] = i % 1000; odd += mix(i, BITS); which[i] = i          /* the same orders, sorted */; }
  long sum = odd & 1;
  for (int k = 0; k < 8; k++) sum += total(amount, which);
  printf("%ld\n", sum);
}
