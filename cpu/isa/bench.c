/* bench.c: runs the loops measure.py writes, and prints what each cost. Linked with one generated .s file.

     bench P|E FROM TO SAMPLES       loops FROM..TO-1 on performance or efficiency cores

   Prints "INDEX cycles cycles ..." a line, in cycles of one pass of the loop, or "INDEX signal N" when the instruction isn't
   allowed here. macOS counts each thread's own cycles, performance and efficiency cores apart, so a sample that moved between
   the two kinds of core is thrown away, and time other programs take is never counted. */
#include <pthread.h>
#include <setjmp.h>
#include <signal.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
typedef uint64_t u64;
typedef void (*Loop)(void);
extern const Loop loops[];
extern void enter(Loop f, u64 passes, void *memory, void *constants);
extern void nothing(void);
extern int thread_selfcounts(uint32_t type, void *buf, size_t size);      /* xnu's sys/resource_private.h: instructions, cycles; P then E */
static sigjmp_buf back;
static volatile sig_atomic_t hit;
static void onsig(int s) { hit = s; siglongjmp(back, 1); }
static char *memory;
static union { uint32_t w[64]; uint64_t d[32]; uint16_t h[128]; uint8_t b[256]; } constants;
static int efficiency, from, to, samples;

/* cycles of `passes` passes on the wanted kind of core; 0 when part of it ran on the other kind */
static u64 once(Loop f, u64 passes) {
  u64 a[4], b[4];
  thread_selfcounts(2, a, sizeof a);
  enter(f, passes, memory, &constants);
  thread_selfcounts(2, b, sizeof b);
  u64 mine = b[efficiency ? 3 : 1] - a[efficiency ? 3 : 1], other = b[efficiency ? 1 : 3] - a[efficiency ? 1 : 3];
  return other ? 0 : mine;
}
static u64 best(Loop f, u64 passes, int tries) {
  u64 low = 0;
  for (int i = 0; i < tries * 20 && tries; i++) { u64 c = once(f, passes); if (c && (!low || c < low)) low = c; if (c) tries--; }
  return low;
}
/* 256 places of 64 bytes, each full of the number of the next place, in one random ring. This chip guesses the value of a load
   that keeps giving the same one, which would hide its latency; here no two in a row are alike. */
static void chase(void) {
  static uint8_t order[256]; static int made;
  uint32_t r = 2463534242u;
  if (!made) {
    for (int i = 0; i < 256; i++) order[i] = i;
    for (int i = 255; i > 0; i--) { r ^= r << 13; r ^= r >> 17; r ^= r << 5; int j = r % (i + 1); uint8_t t = order[i]; order[i] = order[j]; order[j] = t; }
    made = 1;
  }
  memset(memory, 0, 1 << 17);
  for (int i = 0; i < 256; i++) memset(memory + order[i] * 64, order[(i + 1) % 256], 64);
}
static void *run(void *x) {
  pthread_set_qos_class_self_np(efficiency ? QOS_CLASS_BACKGROUND : QOS_CLASS_USER_INTERACTIVE, 0);
  u64 idle = best(nothing, 1, 50);
  for (int i = from; i < to; i++) {
    chase();
    if (sigsetjmp(back, 1)) { printf("%d signal %d\n", i, (int)hit); continue; }
    u64 c = best(loops[i], 8, 3);
    u64 each = c > idle ? (c - idle) / 8 + 1 : 1, passes = 30000 / each;
    if (passes < 8) passes = 8;
    printf("%d", i);
    for (int s = 0, tries = 0; s < samples && tries < samples * 20; tries++) {
      c = once(loops[i], passes);
      if (c) { printf(" %.3f", (double)(c > idle ? c - idle : 0) / passes); s++; }
    }
    printf("\n");
  }
  return 0;
}
int main(int c, char **v) {
  if (c < 5) return 2;
  efficiency = v[1][0] == 'E'; from = atoi(v[2]); to = atoi(v[3]); samples = atoi(v[4]);
  memory = aligned_alloc(16384, 1 << 17);
  memset(memory, 0, 1 << 17);
  for (int i = 0; i < 4; i++) constants.w[i] = 0x3f800000;                     /*  0: 1.0f */
  for (int i = 0; i < 2; i++) constants.d[2 + i] = 0x3ff0000000000000;         /* 16: 1.0  */
  for (int i = 0; i < 8; i++) constants.h[16 + i] = 0x3c00;                    /* 32: 1.0 in 16 bits */
  for (int i = 0; i < 16; i++) constants.b[48 + i] = 1;                        /* 48: bytes of 1 */
  for (int i = 0; i < 4; i++) constants.w[16 + i] = 0x3fb504f3 + i * 7919;     /* 64: about 1.414f, every bit in use */
  for (int i = 0; i < 2; i++) constants.d[10 + i] = 0x3ff6a09e667f3bcd + i;    /* 80: about 1.414 */
  for (int i = 0; i < 8; i++) constants.h[48 + i] = 0x3da8 + i;                /* 96: about 1.414 in 16 bits */
  struct sigaction sa = {.sa_handler = onsig, .sa_flags = SA_NODEFER};
  int s[] = {SIGILL, SIGSEGV, SIGBUS, SIGTRAP, SIGFPE, SIGSYS};
  for (int i = 0; i < 6; i++) sigaction(s[i], &sa, 0);
  run(0);                    /* on the main thread: a thread that waits for a slower one lends it its own priority, and so its kind of core */
  return 0;
}
