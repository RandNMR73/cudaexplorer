/* Four multiplies, each on the last one's result: 4 x 4 cycles = 16 a turn, whatever else is free. */
#include <stddef.h>
#include <stdint.h>
//@ n = 4096
void kernel(size_t n, double *y) {
  __asm__ volatile("fmov d0, #1.0\nfmov d1, #1.0" ::: "d0", "d1");
  for (size_t i = 0; i < n; i++)
    __asm__ volatile(
        "fmul d0, d0, d1\n"
        "fmul d0, d0, d1\n"
        "fmul d0, d0, d1\n"
        "fmul d0, d0, d1\n"
        ::: "d0", "d1");
}
