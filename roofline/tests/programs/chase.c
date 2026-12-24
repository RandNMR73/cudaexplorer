#include <stddef.h>
#include <stdint.h>
//@ n = 4194304
void kernel(size_t n, const uint64_t *restrict next, uint64_t *restrict out) {
  uint64_t p = 1;
  for (size_t i = 0; i < n; i++) p = (p * 1664525 + 1013904223 + next[p]) & (n - 1);
  out[0] = p;
}
//@ out = 1
