/* Eight divisions that need nothing from each other, and one divider that starts one a cycle: 8 cycles a turn. */
#include <stddef.h>
#include <stdint.h>
//@ n = 4096
void kernel(size_t n, double *y) {
  __asm__ volatile("fmov v16.4s, #1.5\nfmov v17.4s, #1.25" ::: "v16", "v17");
  for (size_t i = 0; i < n; i++)
    __asm__ volatile(
        "fdiv v0.4s, v16.4s, v17.4s\n"
        "fdiv v1.4s, v16.4s, v17.4s\n"
        "fdiv v2.4s, v16.4s, v17.4s\n"
        "fdiv v3.4s, v16.4s, v17.4s\n"
        "fdiv v4.4s, v16.4s, v17.4s\n"
        "fdiv v5.4s, v16.4s, v17.4s\n"
        "fdiv v6.4s, v16.4s, v17.4s\n"
        "fdiv v7.4s, v16.4s, v17.4s\n"
        ::: "v0", "v1", "v2", "v3", "v4", "v5", "v6", "v7", "v16", "v17");
}
