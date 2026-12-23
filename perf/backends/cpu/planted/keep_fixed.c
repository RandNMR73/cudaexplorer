/* Copies the keys that belong to this shard. */
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
static size_t keep(uint64_t *restrict out, const uint64_t *restrict keys, size_t n, uint64_t mask) {
  size_t kept = 0;
  for (size_t i = 0; i < n; i++) {
    out[kept] = keys[i];
    kept += (keys[i] & mask) != 0;
  }
  return kept;
}
int main(void) {
  size_t n = 1 << 17;
  uint64_t *keys = malloc(n * 8), *out = malloc(n * 8), s = 88172645463325252ull, sum = 0;
  for (size_t i = 0; i < n; i++) { s ^= s << 13; s ^= s >> 7; s ^= s << 17; keys[i] = s; }
  for (int k = 0; k < 2500; k++) sum += keep(out, keys, n, 1ull << (k % 60)) + out[k];
  printf("%llu\n", (unsigned long long)sum);
}
