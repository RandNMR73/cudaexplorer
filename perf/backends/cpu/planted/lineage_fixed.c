/* Finds the oldest known ancestor of many people. */
#include <stdint.h>
#include <stdio.h>
enum { PEOPLE = 1 << 25, FIRST = 1024, ASKED = 1 << 20 };
static uint32_t parent[PEOPLE];
static uint64_t state = 88172645463325252u;
static uint32_t draw(void) {
  state ^= state << 13; state ^= state >> 7; state ^= state << 17;
  return (uint32_t)(state >> 32);
}
__attribute__((noinline)) static uint64_t oldest(void) {
  uint64_t sum = 0;
  for (int i = 0; i < ASKED; i += 32) {
    uint32_t p[32], moved = 1;
    for (int k = 0; k < 32; k++) p[k] = draw() % PEOPLE;
    while (moved) {
      moved = 0;
      for (int k = 0; k < 32; k++) { const uint32_t up = parent[p[k]]; moved |= up ^ p[k]; p[k] = up; }
    }
    for (int k = 0; k < 32; k++) sum += p[k];
  }
  return sum;
}
int main(void) {
  for (uint32_t i = 0; i < PEOPLE; i++) parent[i] = i < FIRST ? i : draw() % i;
  printf("%llu\n", (unsigned long long)oldest());
}
