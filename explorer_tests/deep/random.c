/* A walk with no pattern over 4,096 lines. The test makes the same walk in Python and compares lines, pages and every reuse distance. */
#include <stddef.h>
#include <stdint.h>
//@ n = 20000
//@ x = 65536
void kernel(size_t n, const uint64_t *x) {
  uint32_t s = 1;
  for (size_t i = 0; i < n; i++) {
    s = s * 1664525u + 1013904223u;
    (void)*(const volatile uint64_t *)&x[s >> 16];
  }
}
