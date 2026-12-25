/* Moves bodies picked in no order. Every visit needs all of a body. An array for each quantity: slower. */
#include <stdio.h>
#include <stdlib.h>

enum { BODIES = 500000, VISITS = 700000 };
static unsigned long long seed = 88172645463325252ull;
static unsigned next(void) { seed ^= seed << 13; seed ^= seed >> 7; seed ^= seed << 17; return (unsigned)(seed >> 20); }
int main(void) {
  double *q[8];
  for (int j = 0; j < 8; j++) { q[j] = aligned_alloc(128, BODIES * sizeof(double)); for (int i = 0; i < BODIES; i++) q[j][i] = j == 0 ? i : j < 6 ? j : j == 6 ? 1 + i % 3 : i % 2; }
  double sum = 0;
  for (int i = 0; i < VISITS; i++) {
    unsigned k = next() % BODIES;
    q[0][k] += q[3][k]; q[1][k] += q[4][k]; q[2][k] += q[5][k];
    sum += q[6][k] * q[0][k] + q[7][k] * (q[1][k] + q[2][k]);
  }
  printf("%g\n", sum);
}
