/* Feeds a herd, one animal after the other: each knows who comes next. */
#include <stdint.h>
#include <stdio.h>
enum { BITS = 12, HERD = 1 << BITS, DAYS = 15000 };
typedef struct Animal { uint32_t next, weight; } Animal;
static Animal herd[HERD] __attribute__((aligned(16384)));
static char names[HERD][120];
/* visits every number below 2^bits once, in no order */
static uint32_t mix(uint32_t x, int bits) {
  const uint32_t mask = (1u << bits) - 1;
  x = x * 2654435761u & mask; x ^= x >> (bits / 2); x = x * 1597334677u & mask; x ^= x >> (bits / 2);
  return x * 2246822519u & mask;
}
__attribute__((noinline)) static void feed(uint32_t who) {
  for (int i = 0; i < HERD; i++) {
    Animal *a = &herd[who];
    a->weight += 1 + (a->weight >> 9 & 3);
    who = a->next;
  }
}
int main(void) {
  for (uint32_t i = 0; i < HERD; i++) { herd[mix(i, BITS)].next = mix((i + 1) % HERD, BITS); herd[i].weight = 300 + (i & 255); }
  for (int d = 0; d < DAYS; d++) feed(mix(0, BITS));
  uint64_t sum = (uint64_t)names[0][0];
  for (int i = 0; i < HERD; i++) sum = sum * 7 + herd[i].weight;
  printf("%llu\n", (unsigned long long)sum);
}
