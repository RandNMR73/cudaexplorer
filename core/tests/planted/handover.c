// handover: a counter in memory. A load that is renamed in a later cycle than the store it reads costs nothing on an M3; in the same cycle, about 6 cycles.
//@ n = 100000

#include <stddef.h>
#define COUNT "ldr x3, [x1]\nadd x3, x3, #1\nstr x3, [x1]\n"
#define LOOP(more) \
  register double *p __asm__("x1") = x; \
  for (size_t i = 0; i < n; i++) __asm__ volatile(COUNT more :: "r"(p) : "x3", "x5", "x6", "x7", "memory");
void near(size_t n, double *x) { LOOP("") }                                  // 5 instructions with the loop's own: the load comes 3 after the store
void far(size_t n, double *x) { LOOP("nop\nnop\nnop\nnop\nnop\nnop\nnop\nnop\n") }   // 13: the load is always in a later cycle, so only the width counts
void kernel(size_t n, double *x) { near(n, x); }
