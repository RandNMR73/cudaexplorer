/* Follows two maps, a small one of the town and a large one of the country, from place to place. */
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
typedef struct Place { uint32_t next, seen; } Place;
typedef struct Map { Place *at; uint32_t places; } Map;
static Map draw(uint32_t places) {
  Map m = {malloc(places * sizeof(Place)), places};
  uint64_t r = 88172645463325252u;
  for (uint32_t i = 0; i < places; i++) m.at[i] = (Place){i, i & 7};
  for (uint32_t i = places - 1; i > 0; i--) {
    r ^= r << 13; r ^= r >> 7; r ^= r << 17;
    const uint32_t j = (uint32_t)(r % i), t = m.at[i].next;
    m.at[i].next = m.at[j].next; m.at[j].next = t;
  }
  Place *in_order = malloc(places * sizeof(Place));       /* stored in the order they are visited */
  for (uint32_t i = 0, at = 0; i < places; i++) { in_order[i] = (Place){(i + 1) % places, m.at[at].seen}; at = m.at[at].next; }
  free(m.at);
  m.at = in_order;
  return m;
}
static uint64_t follow(const Map *m, long steps) {
  uint64_t sum = 0;
  uint32_t at = 0;
  for (; steps; steps--) { sum += m->at[at].seen; at = m->at[at].next; }
  return sum;
}
int main(void) {
  const Map town = draw(1000), country = draw(6000000);
  uint64_t sum = follow(&town, 5000000);
  sum = sum * 3 + follow(&country, 9000000);
  printf("%llu\n", (unsigned long long)sum);
}
