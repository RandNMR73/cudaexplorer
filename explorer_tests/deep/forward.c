/* A counter kept in memory: each load waits for the last turn's store. One round trip through the store, 5.25, and the add, 1: 6.25 a turn. */
#include <stddef.h>
#include <stdint.h>
//@ n = 4096
void kernel(size_t n, uint64_t *y) {
  
  for (size_t i = 0; i < n; i++)
    __asm__ volatile(
        "ldr x9, [%0]\n"
        "add x9, x9, #1\n"
        "str x9, [%0]\n"
        :: "r"(y) : "x9", "memory");
}
