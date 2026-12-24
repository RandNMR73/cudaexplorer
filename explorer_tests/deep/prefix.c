/* Each number is the one before it plus one, through memory and by a moving pointer. The place read is the place the last turn wrote,
   though the two are written differently: 6.25 a turn, as in forward.c. */
#include <stddef.h>
#include <stdint.h>
//@ n = 4096
//@ y = n+1
void kernel(size_t n, uint64_t *y) {
  uint64_t *p = y + 1;
  for (size_t i = 0; i < n; i++)
    __asm__ volatile(
        "ldr x9, [%0, #-8]\n"
        "add x9, x9, #1\n"
        "str x9, [%0], #8\n"
        : "+r"(p) :: "x9", "memory");
}
