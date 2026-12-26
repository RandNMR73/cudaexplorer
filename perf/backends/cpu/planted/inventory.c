/* The worth of everything in stock, in the order of a list. */
#include <stdint.h>
#include <stdio.h>
enum { BITS = 20, ITEMS = 1 << BITS, TIMES = 12 };
typedef struct Item { uint32_t count, price; char about[120]; } Item;
static Item stock[ITEMS] __attribute__((aligned(16384)));
static uint32_t list[ITEMS];
/* visits every number below 2^bits once, in no order */
static uint32_t mix(uint32_t x, int bits) {
  const uint32_t mask = (1u << bits) - 1;
  x = x * 2654435761u & mask; x ^= x >> (bits / 2); x = x * 1597334677u & mask; x ^= x >> (bits / 2);
  return x * 2246822519u & mask;
}
__attribute__((noinline)) static uint64_t worth(void) {
  uint64_t sum = 0;
  for (int i = 0; i < ITEMS; i++) sum += (uint64_t)stock[list[i]].count * stock[list[i]].price;
  return sum;
}
int main(void) {
  for (uint32_t i = 0; i < ITEMS; i++) { stock[i].count = i & 63; stock[i].price = 5 + (i & 1023); list[i] = mix(i, BITS); }
  uint64_t sum = 0;
  for (int t = 0; t < TIMES; t++) { sum = sum * 3 + worth(); __asm__ volatile("" : : : "memory"); }
  printf("%llu\n", (unsigned long long)sum);
}
