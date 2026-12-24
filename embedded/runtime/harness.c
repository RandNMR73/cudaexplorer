/* Runs one function in QEMU: in.bin gives each buffer's length and each number, and says which function; out.bin takes what it left and the
   stack's depth. The files go through semihosting, which reaches only the folder of the run, because QEMU itself is in the explorer's sandbox. */
#include <stddef.h>
#include <stdint.h>
typedef uintptr_t word;
extern char __stack_low[], __stack[];

static word semi(word op, const void *arg) {
#if defined(__aarch64__)
  register word x0 __asm__("x0") = op;
  register const void *x1 __asm__("x1") = arg;
  __asm__ volatile("hlt #0xf000" : "+r"(x0) : "r"(x1) : "memory");
  return x0;
#elif defined(__riscv)
  register word a0 __asm__("a0") = op;
  register const void *a1 __asm__("a1") = arg;
  __asm__ volatile(".balign 16\n.option push\n.option norvc\nslli x0, x0, 0x1f\nebreak\nsrai x0, x0, 7\n.option pop" : "+r"(a0) : "r"(a1) : "memory");
  return a0;
#else
  register word r0 __asm__("r0") = op;
  register const void *r1 __asm__("r1") = arg;
  __asm__ volatile("bkpt #0xab" : "+r"(r0) : "r"(r1) : "memory");
  return r0;
#endif
}
static word open_(const char *name, word length, word mode) { word a[3] = {(word)name, mode, length}; return semi(1, a); }
static void move(word op, word file, void *p, word n) { word a[3] = {file, (word)p, n}; if (n) semi(op, a); }
static void leave(word code) { word a[2] = {0x20026, code}; for (;;) semi(0x20, a); }

void faulted(word pc, word why, word address) {
  word got[3] = {pc, why, address}, f = open_("fault.bin", 9, 5);
  move(5, f, got, sizeof got);
  leave(3);
}
#include "shared.h"
extern char __pool[], __pool_end[];
void em_setup(void), em_target(void), em_reference(void), em_dump(void);
static char *next = __pool;
static word file;
static void em_out(const void *p, unsigned n) { move(5, file, (void *)p, n); }
static void *em_room(__SIZE_TYPE__ bytes, Block **b) {
  *b = (Block *)next;
  char *at = next + ((sizeof(Block) + 15) & ~(word)15);
  if (bytes > (word)(__pool_end - at)) leave(4);
  next = at + ((bytes + 15) & ~(word)15);
  return at;
}

#define FILL 0x5a5aa5a5u
static __attribute__((noinline)) word around(void (*call)(void)) {        /* how deep the stack went under the call */
  volatile uint32_t here = 0, *p;
  for (p = (volatile uint32_t *)__stack_low; p < &here - 16; p++) *p = FILL;
  call();
  for (p = (volatile uint32_t *)__stack_low; p < &here && *p == FILL; p++) {}
  return (word)&here - (word)p;
}

void go(void) {
  char which = 0;
  word f = open_("in.bin", 6, 1);
  move(6, f, args, sizeof args); move(6, f, &which, 1); semi(2, &f);
  em_setup();
  uint32_t deep = (uint32_t)around(which == 'r' ? em_reference : em_target);
  file = open_("out.bin", 7, 5);
  em_dump(); em_flush(); move(5, file, &deep, 4); semi(2, &file);
  leave(0);
}
