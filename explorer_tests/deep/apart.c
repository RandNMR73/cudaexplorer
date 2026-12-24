/* The same three instructions, but the load reads the place beside the one that is written: nothing waits, 1 taken branch a turn. */
#include <stddef.h>
#include <stdint.h>
//@ n = 4096
void kernel(size_t n, uint64_t *y) {
  
  for (size_t i = 0; i < n; i++)
    __asm__ volatile(
        "ldr x9, [%0]\n"
        "add x9, x9, #1\n"
        "str x9, [%0, #8]\n"
        :: "r"(y) : "x9", "memory");
}
