/* Adds up a weight for every large reading. */
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
static int64_t score(const int32_t *r, size_t n, int32_t limit, const int32_t *weight) {
  int64_t total = 0;
  for (size_t i = 0; i < n; i++)
    total += (int64_t)weight[r[i] & 1023] & -(int64_t)(r[i] > limit);
  return total;
}
int main(void) {
  size_t n = 1 << 18;
  int32_t *r = malloc(n * sizeof *r), weight[1024];
  uint32_t s = 2463534242u;
  for (size_t i = 0; i < n; i++) { s ^= s << 13; s ^= s >> 17; s ^= s << 5; r[i] = s >> 8; }
  for (int i = 0; i < 1024; i++) weight[i] = i * 7 % 1000;
  int64_t t = 0;
  for (int k = 0; k < 1500; k++) t += score(r, n, (1 << 23) + k * 4096, weight);
  printf("%lld\n", (long long)t);
  free(r);
}
