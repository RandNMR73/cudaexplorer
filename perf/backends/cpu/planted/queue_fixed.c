/* Everybody in a queue, from first to last, and how long they have waited. */
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
enum { BITS = 14, PEOPLE = 1 << BITS };
typedef struct Person { struct Person *behind; int waited; char rest[52]; } Person;
static Person room[PEOPLE] __attribute__((aligned(16384)));
/* visits every number below 2^bits once, in no order */
static uint32_t mix(uint32_t x, int bits) {
  const uint32_t mask = (1u << bits) - 1;
  x = x * 2654435761u & mask; x ^= x >> (bits / 2); x = x * 1597334677u & mask; x ^= x >> (bits / 2);
  return x * 2246822519u & mask;
}
static Person *place(int i) { return &room[i          /* seated in the order they stand */]; }
__attribute__((noinline)) static long waited(const Person *p) {
  long sum = 0;
  for (; p; p = p->behind) sum += p->waited;
  return sum;
}
int main(void) {
  for (int i = 0; i < PEOPLE; i++) { place(i)->behind = i + 1 < PEOPLE ? place(i + 1) : 0; place(i)->waited = i % 60; }
  long sum = mix(1, BITS) & 1;
  for (int k = 0; k < 4000; k++) { sum += waited(place(0)); __asm__ volatile("" : : : "memory"); }
  printf("%ld\n", sum);
}
