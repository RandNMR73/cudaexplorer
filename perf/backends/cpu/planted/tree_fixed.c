/* Looks up keys in a search tree. */
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
enum { BITS = 21, NODES = 1 << BITS };
typedef struct { uint32_t key; } Node;                /* keys only, the top of the tree together */
#define PLACE(k) (k)
/* visits every number below 2^bits once, in no order */
static uint32_t mix(uint32_t x, int bits) {
  const uint32_t mask = (1u << bits) - 1;
  x = x * 2654435761u & mask; x ^= x >> (bits / 2); x = x * 1597334677u & mask; x ^= x >> (bits / 2);
  return x * 2246822519u & mask;
}
/* node k has the children 2k and 2k + 1; the tree is full, so its keys follow from k */
static uint32_t key_of(uint32_t k) {
  const int depth = 31 - __builtin_clz(k);
  return (2 * (k - (1u << depth)) + 1) << (BITS - 1 - depth);
}
__attribute__((noinline)) static uint32_t look_up(const Node *tree, uint32_t key) {
  uint32_t k = 1, steps = 0;
  while (k < NODES) {
    const uint32_t here = tree[PLACE(k)].key;
    if (here == key) break;
    if (key < here) { k = 2 * k; __asm__ volatile("" : "+r"(k)); }
    else { k = 2 * k + 1; __asm__ volatile("" : "+r"(k)); }
    steps++;
  }
  return steps;
}
int main(void) {
  Node *tree = calloc(NODES, sizeof *tree);
  for (uint32_t k = 1; k < NODES; k++) tree[PLACE(k)].key = key_of(k);
  uint32_t s = 2463534242u;
  long sum = mix(1, BITS) & 1;
  for (int i = 0; i < 400000; i++) { s ^= s << 13; s ^= s >> 17; s ^= s << 5; sum += look_up(tree, (s + (uint32_t)sum) % NODES); }
  printf("%ld\n", sum);
}
