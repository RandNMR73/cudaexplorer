/* Thirty-five instructions that need no unit, and the loop's own two, which go through as one: 36 through a front end of 9, 4 cycles a turn. */
#include <stddef.h>
//@ n = 4096
#define N5 "nop\nnop\nnop\nnop\nnop\n"
void kernel(size_t n, double *y) {
  for (size_t i = 0; i < n; i++)
    __asm__ volatile(N5 N5 N5 N5 N5 N5 N5);
}
