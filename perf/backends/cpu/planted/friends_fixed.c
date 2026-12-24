/* Goes from each person to their best friend, and on. */
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
enum { BITS = 19, PEOPLE = 1 << BITS };
typedef struct { uint32_t friend; } Person;          /* names and addresses are kept elsewhere */
/* visits every number below 2^bits once, in no order */
static uint32_t mix(uint32_t x, int bits) {
  const uint32_t mask = (1u << bits) - 1;
  x = x * 2654435761u & mask; x ^= x >> (bits / 2); x = x * 1597334677u & mask; x ^= x >> (bits / 2);
  return x * 2246822519u & mask;
}
__attribute__((noinline)) static long follow(const Person *all, int steps) {
  long sum = 0;
  uint32_t at = 0;
  for (int i = 0; i < steps; i++) { at = all[at].friend; sum += at; }
  return sum;
}
int main(void) {
  Person *all = calloc(PEOPLE, sizeof *all);
  for (int i = 0; i < PEOPLE; i++) all[mix(i, BITS)].friend = mix((i + 1) % PEOPLE, BITS);
  printf("%ld\n", follow(all, 5 * PEOPLE));
}
