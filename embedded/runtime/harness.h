/* Runs one kernel in QEMU: reads its inputs from in.bin, calls it once, writes the buffers and the stack's depth to out.bin.
   emrun.py writes the few lines around this (the kernel's declaration, its buffers and CALL). The files go through semihosting,
   which reaches only the folder of the run, because QEMU itself is in the explorer's sandbox. */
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
#define FILL 0x5a5aa5a5u
static __attribute__((noinline)) word around(void (*call)(void)) {        /* how deep the stack went under the call */
  volatile uint32_t here = 0, *p;
  for (p = (volatile uint32_t *)__stack_low; p < &here - 16; p++) *p = FILL;
  call();
  for (p = (volatile uint32_t *)__stack_low; p < &here && *p == FILL; p++) {}
  return (word)&here - (word)p;
}
