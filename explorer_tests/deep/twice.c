/* m lines read in order, twice. The second time, m-1 others were touched since: m = 1024 just fits a first cache of 128 KB, m = 1025 doesn't. */
#include <stddef.h>
#include <stdint.h>
//@ n = 1024
//@ x = 16*n
void kernel(size_t n, const uint64_t *x) {
  for (int again = 0; again < 2; again++)
    for (size_t i = 0; i < n; i++) (void)*(const volatile uint64_t *)&x[16 * i];
}
