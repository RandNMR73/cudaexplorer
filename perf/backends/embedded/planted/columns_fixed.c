//@ n = 1024
//@ a = n*n
#include <stddef.h>
#include <stdint.h>

// Along the rows.
void kernel(size_t n, const uint32_t *restrict a, uint32_t *restrict sum) {
  for (size_t c = 0; c < n; c++) sum[c] = 0;
  for (size_t r = 0; r < n; r++)
    for (size_t c = 0; c < n; c++) sum[c] += a[r * n + c];
}
