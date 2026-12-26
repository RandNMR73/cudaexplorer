/* probe.c: runs loops that measure.py writes as machine code, and prints what each cost.

     probe P|E ROUNDS SAMPLES CYCLES FILE        each loop SAMPLES times a round, about CYCLES cycles each time, on performance or efficiency cores

   FILE: "case ID MEMORY KIND ARG EACH" lines, each followed by "code OFFSET TIMES HEXWORDS" lines. A loop is called with x0 = passes, x1 = its memory, x2 = the size of it.
   EACH is what a pass is divided by. Prints "ID ROUND cycles-a-pass" for each sample. macOS counts each thread's own cycles, the two kinds of core apart
   (thread_selfcounts), so time that other programs take isn't in them; a sample that moved between kinds is thrown away. All loops are run once before any is run
   again: a busy moment then spoils one round of many loops and not all rounds of one. */
#include <libkern/OSCacheControl.h>
#include <pthread.h>
#include <setjmp.h>
#include <signal.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mman.h>
#include <time.h>
typedef uint64_t u64;
typedef uint32_t u32;
typedef void (*Loop)(u64, void *, u64);
extern int thread_selfcounts(u32 type, void *buf, size_t size);           /* xnu's sys/resource_private.h: instructions, cycles; P then E */
typedef struct { char id[48]; u64 memory, kind, arg; char *code; size_t bytes; char *data; u64 passes; int dead; } Case;
static int efficiency;
static sigjmp_buf back;
static volatile sig_atomic_t hit;
static void onsig(int s) { hit = s; siglongjmp(back, 1); }

static u64 seed = 88172645463325252ull;
static u64 rnd(void) { seed ^= seed << 13; seed ^= seed >> 7; seed ^= seed << 17; return seed; }

/* What the memory holds. 0: zeros. 1: a ring through every ARG bytes, in random order, of distances from the start.
   2: random bytes, of 0 or 1, that repeat after ARG. 3: 8-byte random numbers below ARG. 4: the byte 1 everywhere. 5: ARG bytes of 0, ARG of 1, and so on; ARG 0: all 0. */
static void fill(Case *c) {
  char *m = c->data;
  if (c->kind == 1) {
    u64 n = c->memory / c->arg; u32 *o = malloc(n * sizeof *o);
    for (u64 i = 0; i < n; i++) o[i] = i;
    for (u64 i = n - 1; i > 0; i--) { u64 j = 1 + rnd() % i; if (j < i) { u32 t = o[i]; o[i] = o[j]; o[j] = t; } }        /* place 0 stays first */
    for (u64 i = 0; i < n; i++) *(u64 *)(m + o[i] * c->arg) = o[(i + 1) % n] * c->arg;
    free(o);
  } else if (c->kind == 2) {
    for (u64 i = 0; i < c->memory; i++) m[i] = i < c->arg ? (rnd() >> 33) & 1 : m[i - c->arg];
  } else if (c->kind == 3) {
    for (u64 i = 0; i + 8 <= c->memory; i += 8) *(u64 *)(m + i) = (rnd() >> 20) % c->arg;
  } else if (c->kind == 5) {
    for (u64 i = 0; i < c->memory; i++) m[i] = c->arg ? i / c->arg & 1 : 0;
  } else memset(m, c->kind == 4 ? 1 : 0, c->memory);
}
static u64 took(Case *c, u64 passes) {
  u64 a[4], b[4];
  int m = efficiency ? 2 : 0, o = 2 - m;
  thread_selfcounts(2, a, sizeof a);
  ((Loop)c->code)(passes, c->data, c->memory);
  thread_selfcounts(2, b, sizeof b);
  return b[o + 1] != a[o + 1] ? 0 : b[m + 1] - a[m + 1];
}
int main(int n, char **v) {
  if (n < 6) return 2;
  efficiency = v[1][0] == 'E';
  int rounds = atoi(v[2]), samples = atoi(v[3]); u64 want = strtoull(v[4], 0, 10);
  FILE *f = fopen(v[5], "r");
  if (!f) return 2;
  Case *cs = 0; size_t count = 0, room = 0; char *line = 0; size_t cap = 0;
  static struct { u64 at, times; char *words; } parts[1 << 12]; int np = 0;
  for (;;) {
    ssize_t got = getline(&line, &cap, f);
    if ((got < 0 || !strncmp(line, "case", 4)) && np) {                                   /* put the last one's code together */
      Case *c = &cs[count - 1]; u64 end = 0;
      for (int i = 0; i < np; i++) { u64 e = parts[i].at + strlen(parts[i].words) / 8 * 4 * parts[i].times; if (e > end) end = e; }
      c->bytes = (end + 32767) & ~16383ull;
      c->code = mmap(0, c->bytes, PROT_READ | PROT_WRITE, MAP_ANON | MAP_PRIVATE, -1, 0);
      if (c->code == MAP_FAILED) return 3;
      for (int i = 0; i < np; i++) {
        size_t k = strlen(parts[i].words) / 8; u32 *to = (u32 *)(c->code + parts[i].at);
        for (size_t j = 0; j < k; j++) { char w[9] = {0}; memcpy(w, parts[i].words + 8 * j, 8); to[j] = (u32)strtoul(w, 0, 16); }
        for (u64 t = 1; t < parts[i].times; t++) memcpy(to + t * k, to, k * 4);
        free(parts[i].words);
      }
      np = 0;
      if (mprotect(c->code, c->bytes, PROT_READ | PROT_EXEC)) { perror("mprotect"); return 3; }
      sys_icache_invalidate(c->code, c->bytes);
    }
    if (got < 0) break;
    if (!strncmp(line, "case", 4)) {
      if (count == room) cs = realloc(cs, (room = room * 2 + 64) * sizeof *cs);
      Case *c = &cs[count++]; memset(c, 0, sizeof *c);
      if (sscanf(line, "case %47s %llu %llu %llu", c->id, &c->memory, &c->kind, &c->arg) != 4) return 2;
      c->data = mmap(0, c->memory + 65536, PROT_READ | PROT_WRITE, MAP_ANON | MAP_PRIVATE, -1, 0);
      if (c->data == MAP_FAILED) return 3;
      fill(c);
    } else {
      char *w = malloc(got + 1);
      if (np == 1 << 12 || sscanf(line, "code %llu %llu %s", &parts[np].at, &parts[np].times, w) != 3) return 2;
      parts[np++].words = w;
    }
  }
  struct sigaction sa = {.sa_handler = onsig, .sa_flags = SA_NODEFER};
  int sig[] = {SIGILL, SIGSEGV, SIGBUS, SIGTRAP, SIGFPE};
  for (int i = 0; i < 5; i++) sigaction(sig[i], &sa, 0);
  /* on the main thread: one that waits for a slower one would lend it its own kind of core */
  pthread_set_qos_class_self_np(efficiency ? QOS_CLASS_BACKGROUND : QOS_CLASS_USER_INTERACTIVE, 0);
  for (int r = 0; r < rounds; r++)
    for (size_t i = 0; i < count; i++) {
      Case *c = &cs[i];
      if (c->dead) continue;
      if (sigsetjmp(back, 1)) { printf("%s signal %d\n", c->id, (int)hit); c->dead = 1; continue; }
      if (!c->passes) {
        u64 p = 4, t = 0;
        for (int tries = 0; tries < 60; tries++) { t = took(c, p); if (t > 30000) break; if (t) p *= 2; }
        c->passes = want * p / (t + 1) + 2;
      }
      took(c, c->passes / 4 + 2);                                                          /* the predictors and caches learn it first */
      for (int s = 0, tries = 0; s < samples && tries < samples * 10; tries++) {
        u64 t = took(c, c->passes);
        if (t) { printf("%s %d %.4f\n", c->id, r, (double)t / c->passes); s++; }
      }
    }
  return 0;
}
