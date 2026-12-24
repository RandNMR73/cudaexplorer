/* ask.c: runs the loops ask.py writes and prints what each cost. Linked with one generated .s file.

     ask P|E SAMPLES CYCLES INDEX...       each of these loops SAMPLES times, about CYCLES cycles each time, on performance or efficiency cores

   Prints "INDEX passes cycles instructions nanoseconds" for each sample, "INDEX signal N" when the loop crashed, and
   "busy X" at the end: how much of all cores' time other programs took meanwhile. macOS counts each thread's own cycles, the two
   kinds of core apart. A sample that moved between them is thrown away, and time other programs take is never counted. What they do to the
   shared caches and to memory still is. ask.py runs all of it again and compares,
   so that a busy moment isn't taken for an answer. */
#include <mach/mach.h>
#include <pthread.h>
#include <setjmp.h>
#include <signal.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mman.h>
#include <time.h>
#include <unistd.h>
typedef uint64_t u64;
typedef void (*Loop)(void);
typedef struct { Loop f; u64 bytes, step, ring; } Case;
extern const Case cases[];
extern const u64 count;
/* f(passes in x16, x0 the place to go on from, x1 the memory, x2 its size less 1, x3 its size); gives x0 back */
extern u64 enter(Loop f, u64 passes, u64 at, void *memory, u64 bytes);
extern int thread_selfcounts(uint32_t type, void *buf, size_t size);      /* xnu's sys/resource_private.h: instructions, cycles; P then E */
static sigjmp_buf back;
static volatile sig_atomic_t hit;
static int efficiency;
static void onsig(int s) { hit = s; siglongjmp(back, 1); }

typedef struct { char *memory; u64 at; } State;

/* A ring through every `step` bytes in random order. Each place holds the next one's distance from the start: a small number, so a
   prefetcher that follows pointers in memory sees none. With steps of a page or more, the line in the page changes too: else they'd all fall into one set of the cache. */
static void ring(char *m, u64 bytes, u64 step) {
  u64 n = bytes / step, r = 88172645463325252ull;
  if (n < 1) return;
  uint32_t *o = malloc(n * sizeof *o);
  for (u64 i = 0; i < n; i++) o[i] = i;
  for (u64 i = n - 1; i > 0; i--) { r ^= r << 13; r ^= r >> 7; r ^= r << 17; u64 j = r % (i + 1); uint32_t t = o[i]; o[i] = o[j]; o[j] = t; }
  /* it must begin at 0 */
  for (u64 i = 0; i < n; i++) if (!o[i]) { o[i] = o[0]; o[0] = 0; break; }
#define AT(i) (o[i] * step + (step >= 4096 ? o[i] * 7 % 31 * 128 : 0))
  for (u64 i = 0; i < n; i++) *(u64 *)(m + AT(i)) = AT((i + 1) % n);
  free(o);
}
typedef struct { u64 cycles, instructions, ns; } Took;
static u64 cpu(void) { return clock_gettime_nsec_np(CLOCK_THREAD_CPUTIME_ID); }
static Took once(const Case *c, State *s, u64 passes) {
  u64 a[4], b[4], t0 = cpu();
  thread_selfcounts(2, a, sizeof a);
  s->at = enter(c->f, passes, s->at, s->memory, c->bytes);
  thread_selfcounts(2, b, sizeof b);
  u64 t1 = cpu();
  int m = efficiency ? 2 : 0, o = 2 - m;
  Took t = {b[m + 1] - a[m + 1], b[m] - a[m], t1 - t0};
  if (b[o + 1] != a[o + 1]) t.cycles = 0;
  return t;
}
static void ticks(u64 *busy, u64 *all) {
  natural_t n; processor_info_array_t info; mach_msg_type_number_t size;
  *busy = *all = 0;
  if (host_processor_info(mach_host_self(), PROCESSOR_CPU_LOAD_INFO, &n, &info, &size)) return;
  for (natural_t i = 0; i < n; i++) for (int k = 0; k < CPU_STATE_MAX; k++) { u64 v = ((uint32_t *)info)[i * CPU_STATE_MAX + k]; *all += v; if (k != CPU_STATE_IDLE) *busy += v; }
  vm_deallocate(mach_task_self(), (vm_address_t)info, size * sizeof(int));
}
int main(int c, char **v) {
  if (c < 4) return 2;
  efficiency = v[1][0] == 'E';
  int samples = atoi(v[2]); u64 want = strtoull(v[3], 0, 10), busy0, all0, busy1, all1;
  /* on the main thread: a thread that waits for a slower one lends it its own priority, and so its kind of core */
  struct sigaction sa = {.sa_handler = onsig, .sa_flags = SA_NODEFER};
  int sig[] = {SIGILL, SIGSEGV, SIGBUS, SIGTRAP, SIGFPE, SIGSYS};
  for (int i = 0; i < 6; i++) sigaction(sig[i], &sa, 0);
  State *st = calloc(count, sizeof *st);
  ticks(&busy0, &all0);
  u64 mine = cpu();
  struct timespec t0, t1;
  clock_gettime(CLOCK_MONOTONIC, &t0);
  for (int a = 4; a < c; a++) {
    u64 i = strtoull(v[a], 0, 10);
    if (i >= count) return 2;
    const Case *k = &cases[i]; State *s = &st[i];
    pthread_set_qos_class_self_np(QOS_CLASS_USER_INTERACTIVE, 0);
    s->memory = mmap(0, k->bytes + 32768, PROT_READ | PROT_WRITE, MAP_ANON | MAP_PRIVATE, -1, 0);
    if (s->memory == MAP_FAILED) { printf("%llu signal 0\n", i); continue; }
    memset(s->memory, 0, k->bytes + 32768);
    if (k->ring) ring(s->memory, k->bytes, k->step);
    if (sigsetjmp(back, 1)) { printf("%llu signal %d\n", i, (int)hit); continue; }
    pthread_set_qos_class_self_np(efficiency ? QOS_CLASS_BACKGROUND : QOS_CLASS_USER_INTERACTIVE, 0);
    volatile u64 passes = 4; Took t = {0};
    for (int tries = 0; tries < 60; tries++) { t = once(k, s, passes); if (t.cycles > 40000) break; if (t.cycles) passes *= 2; }
    u64 each = t.cycles / passes + 1, warm = k->bytes / k->step, most = 40000000 / each + 1, go = want / each + 1;
    once(k, s, warm < most ? warm : most);                                   /* one trip round the memory, so that the caches hold what they would */
    for (int n = 0, tries = 0; n < samples && tries < samples * 20; tries++) {
      t = once(k, s, go);
      if (t.cycles) { printf("%llu %llu %llu %llu %llu\n", i, go, t.cycles, t.instructions, t.ns); n++; }
    }
    munmap(s->memory, k->bytes + 32768);
  }
  clock_gettime(CLOCK_MONOTONIC, &t1);
  ticks(&busy1, &all1);
  double wall = (t1.tv_sec - t0.tv_sec) + (t1.tv_nsec - t0.tv_nsec) / 1e9, own = (cpu() - mine) / 1e9;
  long cores = sysconf(_SC_NPROCESSORS_ONLN);
  double used = all1 > all0 ? (double)(busy1 - busy0) / (all1 - all0) : 0;
  double others = used - own / wall / cores;
  printf("busy %.3f\n", others > 0 ? others : 0);
  return 0;
}
