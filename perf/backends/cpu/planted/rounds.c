/* Every round follows a trail through a big map, then counts the hits in a list of shots. */
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
enum { BITS = 19, PLACES = 1 << BITS, SHOTS = 1 << 18, ROUNDS = 40 };
typedef struct { uint32_t next; char picture[252]; } Place;
static uint8_t shots[SHOTS];
/* visits every number below 2^bits once, in no order */
static uint32_t mix(uint32_t x, int bits) {
  const uint32_t mask = (1u << bits) - 1;
  x = x * 2654435761u & mask; x ^= x >> (bits / 2); x = x * 1597334677u & mask; x ^= x >> (bits / 2);
  return x * 2246822519u & mask;
}
__attribute__((noinline)) static uint32_t trail(const Place *map, uint32_t at) {
  for (int i = 0; i < 50000; i++) at = map[at].next;
  return at;
}
__attribute__((noinline)) static long hits(void) {
  long hit = 0, miss = 0;
  for (int i = 0; i < SHOTS; i++) {
    if (shots[i] < 128) { hit += shots[i]; __asm__ volatile("" : "+r"(hit)); }
    else { miss++; __asm__ volatile("" : "+r"(miss)); }
  }
  return hit - miss;
}
int main(void) {
  Place *map = calloc(PLACES, sizeof *map);
  for (int i = 0; i < PLACES; i++) map[mix(i, BITS)].next = mix((i + 1) % PLACES, BITS);
  uint32_t s = 2463534242u, at = 0;
  for (int i = 0; i < SHOTS; i++) { s ^= s << 13; s ^= s >> 17; s ^= s << 5; shots[i] = s >> 11; }
  long sum = 0;
  for (int k = 0; k < ROUNDS; k++) { at = trail(map, at); sum += hits() + at; }
  printf("%ld\n", sum);
}
