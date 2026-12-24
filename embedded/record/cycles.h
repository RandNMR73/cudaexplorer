/* cycles.h: times a kernel on your own microcontroller and prints a recording that `perf why` can explain.
 *
 * Copy this file into your project, then, once printf reaches your computer:
 *
 *     #include "cycles.h"
 *     boardlog_begin("pico", "fir.c", "kernel", n, 125000000);   // a board from `explorer.py embedded boards`; the clock in Hz
 *     BOARDLOG_TIME("flash", kernel(n, x, h, y));                // one cold run, then five warm ones
 *     BOARDLOG_TIME("ram", kernel_ram(n, x, h, y));              // optional: the same code placed in RAM, which shows what flash costs
 *     BOARDLOG_SAMPLE(kernel(n, x, h, y));                       // Arm only: where the time goes, by interrupting it (repeats the call)
 *     boardlog_end();
 *
 * Save what it prints as fir.boardlog, put the program's .elf beside it as fir.elf, and run
 *     python3 explorer.py perf why fir.boardlog
 *
 * What it touches: the core's cycle counter (DWT on Cortex-M4, M7 and M33, SysTick on M0+, mcycle on RISC-V), and, while sampling, SysTick
 * and the vector table's address, which it puts back. Interrupts of your program that run meanwhile are timed too.
 * Not tried on a real board yet. If something looks wrong, it probably is: please say so.
 */
#ifndef BOARDLOG_CYCLES_H
#define BOARDLOG_CYCLES_H
#include <stdint.h>
#ifndef BOARDLOG_PRINT
#include <stdio.h>
#define BOARDLOG_PRINT printf
#endif
#ifndef BOARDLOG_WARM
#define BOARDLOG_WARM 5
#endif
#ifndef BOARDLOG_SAMPLES
#define BOARDLOG_SAMPLES 1000        /* 4 bytes of RAM each */
#endif
#define BOARDLOG_REG(address) (*(volatile uint32_t *)(uintptr_t)(address))
#if defined(__GNUC__)
#define BOARDLOG_MAYBE __attribute__((unused))
#else
#define BOARDLOG_MAYBE
#endif

/* ---- the cycle counter */
#if defined(BOARDLOG_NOW)                                   /* your own: 32 bits, counting up */
#define BOARDLOG_TIMER "own"
static BOARDLOG_MAYBE void boardlog_start_counter(void) {}
static BOARDLOG_MAYBE int boardlog_too_long(void) { return 0; }
#elif defined(__riscv)
#define BOARDLOG_TIMER "mcycle"
static inline uint32_t boardlog_now(void) { uint32_t v; __asm__ volatile("csrr %0, mcycle" : "=r"(v)); return v; }
/* Hazard3 starts with its counters held still: mcountinhibit is 0x320. */
static BOARDLOG_MAYBE void boardlog_start_counter(void) { __asm__ volatile("csrci 0x320, 1"); }
static BOARDLOG_MAYBE int boardlog_too_long(void) { return 0; }
#define BOARDLOG_NOW() boardlog_now()
#elif defined(__ARM_ARCH_6M__) || defined(__ARM_ARCH_8M_BASE__)
#define BOARDLOG_TIMER "systick"                            /* 24 bits: at most 16.7 million cycles a run */
#define BOARDLOG_MASK 0xffffffu
static BOARDLOG_MAYBE void boardlog_start_counter(void) {
  BOARDLOG_REG(0xE000E010) = 0;
  BOARDLOG_REG(0xE000E014) = BOARDLOG_MASK;
  BOARDLOG_REG(0xE000E018) = 0;                             /* also clears COUNTFLAG */
  BOARDLOG_REG(0xE000E010) = 5;                             /* the core's clock, no interrupt */
}
static BOARDLOG_MAYBE int boardlog_too_long(void) { return (BOARDLOG_REG(0xE000E010) >> 16) & 1; }
#define BOARDLOG_NOW() (0u - BOARDLOG_REG(0xE000E018))      /* it counts down */
#else
#define BOARDLOG_TIMER "dwt"
static BOARDLOG_MAYBE void boardlog_start_counter(void) {
  BOARDLOG_REG(0xE000EDFC) |= 1u << 24;                     /* DEMCR.TRCENA */
#if defined(__ARM_ARCH_7EM__)
  BOARDLOG_REG(0xE0001FB0) = 0xC5ACCE55;                    /* the M7 locks it; elsewhere this does nothing */
#endif
  BOARDLOG_REG(0xE0001004) = 0;
  BOARDLOG_REG(0xE0001000) |= 1;
}
static BOARDLOG_MAYBE int boardlog_too_long(void) { return 0; }
#define BOARDLOG_NOW() BOARDLOG_REG(0xE0001004)
#endif
#ifndef BOARDLOG_MASK
#define BOARDLOG_MASK 0xffffffffu
#endif

/* ---- the flash cache of a Pico: emptied before a cold run, and its own counters read around a warm one */
#if defined(PICO_SDK_VERSION_MAJOR)
#include "hardware/structs/xip_ctrl.h"
#if PICO_SDK_VERSION_MAJOR >= 2
#include "hardware/xip_cache.h"
#define BOARDLOG_EMPTY() xip_cache_invalidate_all()
#else
#define BOARDLOG_EMPTY() (xip_ctrl_hw->flush = 1, (void)xip_ctrl_hw->flush)
#endif
#define BOARDLOG_CACHE_START() (xip_ctrl_hw->ctr_hit = 0, xip_ctrl_hw->ctr_acc = 0)
#define BOARDLOG_CACHE_PRINT(where) BOARDLOG_PRINT("cache %s %lu %lu\n", where, (unsigned long)xip_ctrl_hw->ctr_hit, (unsigned long)xip_ctrl_hw->ctr_acc)
#else
#define BOARDLOG_EMPTY() ((void)0)
#define BOARDLOG_CACHE_START() ((void)0)
#define BOARDLOG_CACHE_PRINT(where) ((void)0)
#endif

static BOARDLOG_MAYBE void boardlog_begin(const char *board, const char *file, const char *function, unsigned long n, unsigned long clock) {
  BOARDLOG_PRINT("boardlog 1\nkind mcu\nboard %s\nfile %s\nfunction %s\nn %lu\nclock %lu\ntimer %s\n", board, file, function, n, clock, BOARDLOG_TIMER);
}

static BOARDLOG_MAYBE void boardlog_end(void) { BOARDLOG_PRINT("end\n"); }

/* `where` is "flash" or "ram": where the kernel's code is. */
#define BOARDLOG_TIME(where, call) do {                                                              \
    for (int run_ = 0; run_ <= BOARDLOG_WARM; run_++) {                                              \
      if (!run_) BOARDLOG_EMPTY();                                                                   \
      if (run_ == BOARDLOG_WARM) BOARDLOG_CACHE_START();                                             \
      boardlog_start_counter();                                                                      \
      uint32_t from_ = BOARDLOG_NOW();                                                               \
      call;                                                                                          \
      uint32_t took_ = (BOARDLOG_NOW() - from_) & BOARDLOG_MASK;                                     \
      if (boardlog_too_long()) BOARDLOG_PRINT("too_long %s\n", where);                               \
      else BOARDLOG_PRINT("run %s %s %lu\n", where, run_ ? "warm" : "cold", (unsigned long)took_);   \
    }                                                                                                \
    BOARDLOG_CACHE_PRINT(where);                                                                     \
  } while (0)

/* ---- samples: SysTick interrupts the kernel at uneven intervals and notes the address it was at */
#if defined(__arm__) && !defined(BOARDLOG_NO_SAMPLES)
static volatile uint32_t boardlog_pc[BOARDLOG_SAMPLES], boardlog_count, boardlog_random = 1;
static uint32_t boardlog_vectors[256] __attribute__((aligned(1024)));

__attribute__((used)) static void boardlog_note(const uint32_t *frame) {
  if (boardlog_count < BOARDLOG_SAMPLES) boardlog_pc[boardlog_count++] = frame[6];    /* r0-r3, r12, lr, pc */
  uint32_t r = boardlog_random;
  r ^= r << 13; r ^= r >> 17; r ^= r << 5;
  boardlog_random = r;
  BOARDLOG_REG(0xE000E014) = 4000 + (r & 4095);             /* uneven, so it can't keep step with a loop */
}

__attribute__((naked, used)) static void boardlog_tick(void) {
  __asm__ volatile(".syntax unified\n mov r1, lr\n movs r0, #4\n tst r1, r0\n beq 1f\n mrs r0, psp\n b 2f\n1: mrs r0, msp\n2: push {r3, lr}\n bl %c0\n pop {r3, pc}\n" ::"i"(boardlog_note));
}

static BOARDLOG_MAYBE void boardlog_sampling(int on) {
  static uint32_t before;
  if (on) {
    before = BOARDLOG_REG(0xE000ED08);                      /* VTOR */
    for (int i = 0; i < 256; i++) boardlog_vectors[i] = BOARDLOG_REG(before + 4 * i);
    boardlog_vectors[15] = (uint32_t)(uintptr_t)boardlog_tick | 1;
    boardlog_count = 0;
    BOARDLOG_REG(0xE000E010) = 0;
    BOARDLOG_REG(0xE000ED08) = (uint32_t)(uintptr_t)boardlog_vectors;
    __asm__ volatile("dsb\n isb");
    BOARDLOG_REG(0xE000E014) = 5000;
    BOARDLOG_REG(0xE000E018) = 0;
    BOARDLOG_REG(0xE000E010) = 7;                           /* the core's clock, with the interrupt */
  } else {
    BOARDLOG_REG(0xE000E010) = 0;
    BOARDLOG_REG(0xE000ED08) = before;
    __asm__ volatile("dsb\n isb");
  }
}

static BOARDLOG_MAYBE void boardlog_print_samples(void) {
  for (uint32_t i = 0; i < boardlog_count; i++) {
    uint32_t at = boardlog_pc[i], same = 0;
    if (at == 1) continue;                                  /* counted already: no code is at address 1 */
    for (uint32_t k = i; k < boardlog_count; k++) if (boardlog_pc[k] == at) { same++; if (k > i) boardlog_pc[k] = 1; }
    BOARDLOG_PRINT("pc 0x%08lx %lu\n", (unsigned long)at, (unsigned long)same);
  }
}

/* SysTick stops being your program's clock meanwhile: HAL_Delay and the like need it set up again afterwards. */
#define BOARDLOG_SAMPLE(call) do {                                                                   \
    boardlog_sampling(1);                                                                            \
    for (uint32_t tries_ = 0; boardlog_count < BOARDLOG_SAMPLES && tries_ < 100000; tries_++) call;  \
    boardlog_sampling(0);                                                                            \
    boardlog_print_samples();                                                                        \
  } while (0)
#else
#define BOARDLOG_SAMPLE(call) ((void)0)
#endif
#endif
