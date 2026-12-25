/* Moves bodies picked in no order. Every visit needs all of a body. */
#include <stdio.h>
#include <stdlib.h>
typedef struct { double x, y, z, vx, vy, vz, mass, charge; } Body;
enum { BODIES = 500000, VISITS = 700000 };
static unsigned long long seed = 88172645463325252ull;
static unsigned next(void) { seed ^= seed << 13; seed ^= seed >> 7; seed ^= seed << 17; return (unsigned)(seed >> 20); }
int main(void) {
  Body *bodies = aligned_alloc(128, BODIES * sizeof *bodies);
  for (int i = 0; i < BODIES; i++) bodies[i] = (Body){.x = i, .y = 1, .z = 2, .vx = 3, .vy = 4, .vz = 5, .mass = 1 + i % 3, .charge = i % 2};
  double sum = 0;
  for (int i = 0; i < VISITS; i++) {
    unsigned k = next() % BODIES;
    Body *b = &bodies[k];
    b->x += b->vx; b->y += b->vy; b->z += b->vz;
    sum += b->mass * b->x + b->charge * (b->y + b->z);
  }
  printf("%g\n", sum);
}
