// queues: one pair of loops for each queue of an Apple M3 performance core. The first of a pair just fits, and the second fills the queue.
//
// Each turn has a chain A of 24 square roots (13 cycles each, so 312), some instructions, and a chain B of 24 more that needs nothing from A.
// While the instructions between fit into the core behind the unfinished A, B starts at once and a turn takes about 312 cycles, and a few to get going.
// When a queue is full, B can't come in before A leaves. By hand: at most 2 x 312 = 624 and a few, less what B gains as A goes link by link.
//@ n = 200

#include <stddef.h>
#define R2(x) x x
#define R5(x) x x x x x
#define R10(x) R2(R5(x))
#define R20(x) R2(R10(x))
#define R50(x) R5(R10(x))
#define R100(x) R10(R10(x))
#define ROOTS(r) R20("fsqrt " r ", " r "\n") R2(R2("fsqrt " r ", " r "\n"))
#define USED "x3", "x4", "x5", "x6", "x7", "x9", "x20", "x21", "x22", "v0", "v1", "v5", "v6", "v7", "cc", "memory"

// between two chains of square roots
#define LOOP(between) \
  register double *p __asm__("x1") = x; \
  __asm__ volatile("fmov d0, #1.0\nfmov d1, #1.0\nmov x6, #0\nmov x7, #1\nmov x9, #0\n" ::: USED); \
  for (size_t i = 0; i < n; i++) \
    __asm__ volatile(ROOTS("d0") between ROOTS("d1") "fmax d0, d0, d1\nfmov d1, d0\n" :: "r"(p) : USED);

// between a chain of 26 divisions (7 cycles each, 182) and one of 60 multiplications (3 each, 180), for what fills a queue of the vector side
#define LOOP_INT(between) \
  register double *p __asm__("x1") = x; \
  __asm__ volatile("mov x20, #1\nmov x21, #1\nmov x22, #1\nfmov v6.4s, #1.0\nfmov v7.4s, #1.0\n" ::: USED); \
  for (size_t i = 0; i < n; i++) \
    __asm__ volatile(R20("sdiv x20, x20, x21\n") R5("sdiv x20, x20, x21\n") "sdiv x20, x20, x21\n" between R50("mul x22, x22, x21\n") R10("mul x22, x22, x21\n") "and x20, x20, x22\nmov x22, x20\n" :: "r"(p) : USED);

#define ADD "add x5, x6, x7\n"
#define FADD "fadd v5.4s, v6.4s, v7.4s\n"
#define WAIT "fmov x5, d0\n"                                    // not there before A is through

void integers_fit(size_t n, double *x) { LOOP(R100(ADD) R100(ADD) R100(ADD)) }                                       // 300 results, 343 registers
void integers_full(size_t n, double *x) { LOOP(R100(ADD) R100(ADD) R100(ADD) R100(ADD)) }                            // 400
void flags_fit(size_t n, double *x) { LOOP(R100("cmp x6, x7\n")) }                                                   // 100 of 118
void flags_full(size_t n, double *x) { LOOP(R100("cmp x6, x7\n") R50("cmp x6, x7\n")) }                              // 150
void branches_fit(size_t n, double *x) { LOOP(R100("tbnz x9, #5, 1f\n1:\n")) }                                       // 100 of 135
void branches_full(size_t n, double *x) { LOOP(R100("tbnz x9, #5, 1f\n1:\n") R50("tbnz x9, #5, 1f\n1:\n")) }         // 150
void window_fits(size_t n, double *x) { LOOP(R100("ldr x5, [x1]\nstr x9, [x1, #64]\n") R20("ldr x5, [x1]\nstr x9, [x1, #64]\n")) }                          // 240 loads and stores: a group each, of 315
void window_full(size_t n, double *x) { LOOP(R100("ldr x5, [x1]\nstr x9, [x1, #64]\n") R50("ldr x5, [x1]\nstr x9, [x1, #64]\n") R20("ldr x5, [x1]\nstr x9, [x1, #64]\n")) }   // 340
void names_fit(size_t n, double *x) { LOOP(R100("mov x5, x6\n") R100("mov x5, x6\n") R100("mov x5, x6\n") R100("mov x5, x6\n") R100("mov x5, x6\n")) }      // 500 copies of about 650
void names_full(size_t n, double *x) { LOOP(R100("mov x5, x6\n") R100("mov x5, x6\n") R100("mov x5, x6\n") R100("mov x5, x6\n") R100("mov x5, x6\n") R100("mov x5, x6\n") R100("mov x5, x6\n")) }   // 700
void waiting_fit(size_t n, double *x) { LOOP(WAIT R100("add x4, x5, x5\n") R50("add x4, x5, x5\n")) }                // 150 waiting adds of 189
void waiting_full(size_t n, double *x) { LOOP(WAIT R100("add x4, x5, x5\n") R100("add x4, x5, x5\n") R20("add x4, x5, x5\n")) }                             // 220
void multiplies_fit(size_t n, double *x) { LOOP(WAIT R50("mul x4, x5, x5\n")) }                                      // 50 of 64
void multiplies_full(size_t n, double *x) { LOOP(WAIT R50("mul x4, x5, x5\n") R20("mul x4, x5, x5\n") R10("mul x4, x5, x5\n")) }                            // 80
void addresses_fit(size_t n, double *x) { LOOP(WAIT "and x5, x5, #1\n" R50("ldr x4, [x1, x5]\n")) }                  // 50 loads whose address waits, of 70
void addresses_full(size_t n, double *x) { LOOP(WAIT "and x5, x5, #1\n" R50("ldr x4, [x1, x5]\n") R50("ldr x4, [x1, x5]\n")) }                              // 100
void vectors_fit(size_t n, double *x) { LOOP_INT(R100(FADD) R100(FADD) R100(FADD)) }                                 // 300 results, 386 registers
void vectors_full(size_t n, double *x) { LOOP_INT(R100(FADD) R100(FADD) R100(FADD) R100(FADD) R50(FADD)) }           // 450
void vectors_waiting_fit(size_t n, double *x) { LOOP_INT("fmov d5, x20\n" R100("fadd v4.4s, v5.4s, v5.4s\n") R50("fadd v4.4s, v5.4s, v5.4s\n")) }           // 150 of 174
void vectors_waiting_full(size_t n, double *x) { LOOP_INT("fmov d5, x20\n" R100("fadd v4.4s, v5.4s, v5.4s\n") R100("fadd v4.4s, v5.4s, v5.4s\n") R20("fadd v4.4s, v5.4s, v5.4s\n")) }   // 220
void kernel(size_t n, double *x) { integers_full(n, x); }
