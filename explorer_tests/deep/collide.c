/* Sixteen lines 16 KB apart, read over and over. They fill 2 KB, but in a first cache of 128 KB with 8 places in each set they all want the same set. */
#include <stddef.h>
#include <stdint.h>
//@ n = 1600
//@ x = 32768
void kernel(size_t n, const uint64_t *x) {
  for (size_t i = 0; i < n; i++) (void)*(const volatile uint64_t *)&x[(i % 16) * 2048];
}
