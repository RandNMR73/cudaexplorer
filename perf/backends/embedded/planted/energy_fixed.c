//@ n = 512
//@ out = 1
#include <stddef.h>
#include <stdint.h>

// The numbers are below 64, so each block's sum fits 32 bits.
void kernel(size_t n, const int32_t *restrict x, int64_t *restrict out) {
  int64_t sum = 0;
  for (size_t i = 0; i < n;) {
    int32_t part = 0;
    size_t end = i + 4096 < n ? i + 4096 : n;
    for (; i < end; i++) part += x[i] * x[i];
    sum += part;
  }
  out[0] = sum;
}
