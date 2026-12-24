/* bare.c: runs one kernel once on an emulated processor that has no operating system, and prints what it made. emulate.py writes
   job.h (the kernel's declaration, its arguments and sizes) and links this with the very object file the listing was made from.
   Lines it prints: "@V BYTES" the vector length the processor reported, "@I COUNT" instructions the call ran as the emulator counted
   them, "@D HEX" one result buffer, "@F KIND PC" it stopped on a fault, "@E" done. There is no time here: an emulator has none to give. */
#include <stddef.h>
#include <stdint.h>

typedef struct { size_t size, count; int kind, out; } Param;      /* kind: 0 float, 1 double, 2 a whole number of `size` bytes */
#define MOST 16
static char *buf[MOST];
#include "job.h"                                   /* NP, N, params[], call(); or CALLS and given[], for a function called through calls/ */
#ifdef CALLS
#undef MOST
#include "shared.h"
#define NP 0
static const Param params[1];
void em_setup(void), em_target(void), em_dump(void);
#endif

#if defined(__aarch64__)
#define ARENA 0x41000000ull
static void put(char c) { *(volatile uint32_t *)0x09000000 = (uint8_t)c; }
static uint64_t counted(void) { uint64_t v; __asm__ volatile("isb\n mrs %0, pmevcntr0_el0" : "=r"(v)); return (uint32_t)v; }
static void stop(void) { register uint64_t x0 __asm__("x0") = 0x84000008; __asm__ volatile("hvc #0" : "+r"(x0)); }
#elif defined(__x86_64__)
#define ARENA 0x1000000ull
static void out(uint16_t port, char c) { __asm__ volatile("outb %0, %1" :: "a"(c), "Nd"(port)); }
static void put(char c) { out(0xe9, c); }
static uint64_t counted(void) { uint32_t a, d; __asm__ volatile("rdtsc" : "=a"(a), "=d"(d)); return (uint64_t)d << 32 | a; }      /* Bochs moves it on by one an instruction */
static void stop(void) { for (const char *s = "Shutdown"; *s; s++) out(0x8900, *s); }
#else
#define ARENA 0x81000000ull
static void put(char c) { *(volatile uint8_t *)0x10000000 = (uint8_t)c; }
static uint64_t counted(void) { uint64_t v; __asm__ volatile("csrr %0, minstret" : "=r"(v)); return v; }
static void stop(void) { *(volatile uint32_t *)0x100000 = 0x5555; }
#endif

static void say(const char *s) { while (*s) put(*s++); }
static void hex(uint64_t v, int digits) { while (digits--) put("0123456789abcdef"[v >> digits * 4 & 15]); }

/* the same as fill() in harness.h, so that results can be laid beside a native run's */
static void fill(char *p, const Param *q, uint32_t seed) {
  uint32_t s = seed * 2654435761u + 1;
  for (size_t i = 0; i < q->count; i++) {
    s ^= s << 13; s ^= s >> 17; s ^= s << 5;
    if (q->kind == 0) ((float *)p)[i] = 0.5f + (float)(s >> 9) / 8388608.0f;
    else if (q->kind == 1) ((double *)p)[i] = 0.5 + (double)(s >> 9) / 8388608.0;
    else if (q->size == 8) ((int64_t *)p)[i] = s & 63;
    else if (q->size == 2) ((int16_t *)p)[i] = (int16_t)(s & 63);
    else if (q->size == 1) ((int8_t *)p)[i] = (int8_t)(s & 63);
    else ((int32_t *)p)[i] = (int32_t)(s & 63);
  }
}

void fault(uint64_t kind, uint64_t pc) {
  say("\n@F "); hex(kind, 8); say(" "); hex(pc, 16); say("\n");
  stop();
  for (;;) {}
}

#ifdef CALLS
static uint64_t arena = ARENA;
static void *em_room(__SIZE_TYPE__ bytes, Block **b) {
  *b = (Block *)arena;
  uint64_t at = (arena + sizeof **b + 63) & ~63ull;
  arena = (at + bytes + 15) & ~15ull;
  return (void *)at;
}
static void em_out(const void *p, unsigned n) { for (unsigned i = 0; i < n; i++) hex(((const uint8_t *)p)[i], 2); }
#define call(n) em_target()
#endif

void bare(uint64_t vector_bytes) {
  uint64_t at = ARENA;
  (void)at;
#ifdef CALLS
  for (int i = 0; i < MOST; i++) args[i] = given[i];
  em_setup();
#endif
  for (int i = 0; i < NP; i++) {
    at = (at + 16383) & ~16383ull;
    buf[i] = (char *)at + 256 * i;                 /* aligned and set apart as in harness.h */
    at += params[i].size * params[i].count + 256 * i;
    fill(buf[i], &params[i], (uint32_t)i + 1);
  }
  say("\n@V "); hex(vector_bytes, 8);
  const uint64_t a = counted();
  call(N);
  const uint64_t b = counted();
  say("\n@I "); hex(b - a, 16);
  for (int i = 0; i < NP; i++) {
    if (!params[i].out) continue;
    say("\n@D ");
    for (size_t k = 0; k < params[i].size * params[i].count; k++) hex((uint8_t)buf[i][k], 2);
  }
#ifdef CALLS
  say("\n@D "); em_dump(); em_flush();
#endif
  say("\n@E\n");
  stop();
  for (;;) {}
}

/* What a compiler may call on its own. Built with -fno-builtin, or these loops would become calls to themselves. */
void *memcpy(void *d, const void *s, size_t n) { for (size_t i = 0; i < n; i++) ((char *)d)[i] = ((const char *)s)[i]; return d; }
void *memmove(void *d, const void *s, size_t n) {
  if ((uintptr_t)d < (uintptr_t)s) return memcpy(d, s, n);
  while (n--) ((char *)d)[n] = ((const char *)s)[n];
  return d;
}
void *memset(void *d, int c, size_t n) { for (size_t i = 0; i < n; i++) ((char *)d)[i] = (char)c; return d; }
int memcmp(const void *a, const void *b, size_t n) {
  for (size_t i = 0; i < n; i++) if (((const uint8_t *)a)[i] != ((const uint8_t *)b)[i]) return ((const uint8_t *)a)[i] - ((const uint8_t *)b)[i];
  return 0;
}
#if defined(__APPLE__)
void bzero(void *d, size_t n) { memset(d, 0, n); }
static void pattern(char *d, const char *p, size_t n, size_t k) { for (size_t i = 0; i < n; i++) d[i] = p[i % k]; }
void memset_pattern4(void *d, const void *p, size_t n) { pattern(d, p, n, 4); }
void memset_pattern8(void *d, const void *p, size_t n) { pattern(d, p, n, 8); }
void memset_pattern16(void *d, const void *p, size_t n) { pattern(d, p, n, 16); }
#endif
float sqrtf(float x) { return __builtin_elementwise_sqrt(x); }
double sqrt(double x) { return __builtin_elementwise_sqrt(x); }
