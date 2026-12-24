//@ n = 1024
//@ a = n*n
#include <stddef.h>
#include <stdint.h>

// Down the columns of a 4 MB array: every load is in another cache line, and another page.
void kernel(size_t n, const uint32_t *restrict a, uint32_t *restrict sum) {
  for (size_t c = 0; c < n; c++) {
    uint32_t s = 0;
    for (size_t r = 0; r < n; r++) s += a[r * n + c];
    sum[c] = s;
  }
}
