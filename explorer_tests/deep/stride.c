/* One number in every sixteen floats: 64 bytes a step, so 1,024 reads touch 512 lines of 128 bytes and use 8 bytes of each. */
#include <stddef.h>
//@ n = 1024
//@ x = 16*n
void kernel(size_t n, const float *x) {
  for (size_t i = 0; i < n; i++) (void)*(const volatile float *)&x[16 * i];
}
