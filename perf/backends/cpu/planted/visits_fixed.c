/* A salesman's route through many towns, and how long each leg takes. */
#include <math.h>
#include <stdint.h>
#include <stdio.h>
enum { BITS = 21, TOWNS = 1 << BITS };
typedef struct Town { uint32_t next; float x, y; char about[52]; } Town;
static Town town[TOWNS] __attribute__((aligned(16384)));
static uint32_t order[TOWNS];
__attribute__((noinline)) static double route(uint32_t at) {
  double time = 0;
  float x = 0, y = 0;
  for (int i = 0; i < TOWNS; i++) {
    const Town *t = &town[at];
    const float dx = t->x - x, dy = t->y - y;
    time += sqrtf(dx * dx + dy * dy) / (t->x + 50);
    x = t->x; y = t->y;
    at = t->next;
  }
  return time;
}
int main(void) {
  for (uint32_t i = 0; i < TOWNS; i++) order[i] = i;
  for (uint32_t i = 0; i < TOWNS; i++) town[order[i]] = (Town){order[(i + 1) % TOWNS], (float)(i % 101), (float)(i % 89), ""};
  double time = 0;
  for (int k = 0; k < 3; k++) { time += route(order[0]); __asm__ volatile("" : : : "memory"); }
  printf("%.6f\n", time);
}
