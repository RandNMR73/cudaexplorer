// int8 dot product, the core of quantized inference.
// On ARM look for sdot; on x86 AVX2 the compiler widens and uses
// vpmaddwd. x86-64-v4 with -mavx512vnni gives vpdpbusd: simulated and
// modelled only, because Rosetta 2 doesn't run AVX-512.
//@ n = 4096
//@ out = 1

#include <stddef.h>
#include <stdint.h>

void kernel(size_t n, const int8_t *restrict x, const int8_t *restrict w, int32_t *restrict out) {
  int32_t s = 0;
  for (size_t i = 0; i < n; i++)
    s += x[i] * w[i];
  out[0] = s;
}
