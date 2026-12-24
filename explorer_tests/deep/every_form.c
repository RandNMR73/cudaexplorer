/* Loads and stores of many forms, the stack included. The test compares each address with one worked out here, and the results with a plain run's. */
#include <stddef.h>
#include <stdint.h>
#include <string.h>
//@ n = 64
//@ x = 4*n
//@ y = 4*n
void kernel(size_t n, const float *x, float *y) {
  volatile float kept[8];
  for (size_t i = 0; i < 8; i++) kept[i] = x[i];
  __asm__ volatile(
      "mov x9, #2\nmov w10, #-1\nadd x11, %1, #64\n"
      "ldr s0, [%0, #4]\n"
      "ldr d1, [%0, x9, lsl #3]\n"
      "ldr s2, [%0, w10, sxtw #2]\n"
      "ldp q3, q4, [%0], #32\n"
      "ldr h5, [%0, #2]!\n"
      "ld4 {v16.4s, v17.4s, v18.4s, v19.4s}, [%0]\n"
      "ld1r {v20.2d}, [%0]\n"
      "mov x16, #8\nmov x17, %1\n"
      "str s0, [x17, x16]\n"
      "stur q3, [x11, #-3]\n"
      "strb w10, [%1, #1]\n"
      "ldadd w9, w12, [%1]\n"
      "2: ldaxr w12, [%1]\nadd w12, w12, #1\nstlxr w13, w12, [%1]\ncbnz w13, 2b\n"
      : "+r"(x), "+r"(y) :: "x9", "x10", "x11", "x12", "x13", "x16", "x17", "v0", "v1", "v2", "v3", "v4", "v5", "v16", "v17", "v18", "v19", "v20", "memory", "cc");
  memcpy(y + n, x - 1, 100 * sizeof(float));
  y[0] = kept[n & 7];
}
