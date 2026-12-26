/* calibrate.c: loops whose events are known by construction, and what each event costs on this chip.
   Each test runs on a thread of its own and prints "P name tid iterations instructions cycles" for performance cores, then the last two for efficiency cores, then nanojoules and ticks on each kind; costs.py and joules.py read them. */
#include <pthread.h>
#include <stdatomic.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#include <unistd.h>
typedef uint64_t u64;
static u64 now(void) { return clock_gettime_nsec_np(CLOCK_UPTIME_RAW); }
static u64 until;
static double ms_ = 60;
static int slow_;                      /* ask for the efficiency cores instead */
#define N0 4096
#define LOOP(...) { u64 it = 0; while (now() < until) { for (int i_ = 0; i_ < N0; i_++) { __VA_ARGS__ } it += N0; } return it; }
#define R8(x) x x x x x x x x
#define A(s) __asm__ volatile(s);
/* chains: eight dependent operations an iteration */
#define CHAIN(name, clob, op) static u64 name(void *a) { LOOP(__asm__ volatile(R8(op "\n") ::: clob);) }
CHAIN(lat_add, "x9", "add x9, x9, #1")
CHAIN(lat_mul, "x9", "mul x9, x9, x9")
CHAIN(lat_fadd, "v0", "fadd d0, d0, d0")
CHAIN(lat_fmul, "v0", "fmul d0, d0, d0")
CHAIN(lat_fmadd, "v0", "fmadd d0, d0, d0, d0")
CHAIN(lat_vfadd, "v0", "fadd v0.4s, v0.4s, v0.4s")
CHAIN(lat_vfmla, "v0", "fmla v0.4s, v0.4s, v0.4s")
CHAIN(lat_vadd, "v0", "add v0.4s, v0.4s, v0.4s")
static u64 lat_fdiv(void *a) { double x = 1.5, y = 1.0000001; LOOP(__asm__ volatile(R8("fdiv %d0, %d0, %d1\n") : "+w"(x) : "w"(y));) }
static u64 lat_fdivs(void *a) { float x = 1.5, y = 1.00001f; LOOP(__asm__ volatile(R8("fdiv %s0, %s0, %s1\n") : "+w"(x) : "w"(y));) }
static u64 lat_fsqrt(void *a) { double x = 1.5; LOOP(__asm__ volatile(R8("fsqrt %d0, %d0\n") : "+w"(x));) }
static u64 lat_sdiv(void *a) { u64 x = 1ull << 60, y = 1; LOOP(__asm__ volatile(R8("sdiv %0, %0, %1\n") : "+r"(x) : "r"(y));) }
/* one value a turn that goes through memory: at times the core hands it over without any wait */
static u64 lat_forward_one(void *a) { static u64 m; LOOP(__asm__ volatile("ldr x9, [%0]\nadd x9, x9, #1\nstr x9, [%0]\n" :: "r"(&m) : "x9", "memory");) }
/* four locked additions to four lines: how soon the next can start */
static u64 thr_atomic(void *a) { static u64 m[64] __attribute__((aligned(128))); LOOP(for (int k = 0; k < 4; k++) atomic_fetch_add_explicit((_Atomic u64 *)&m[k * 16], 1, memory_order_relaxed);) }
static u64 lat_forward(void *a) { static u64 m; LOOP(__asm__ volatile(R8("ldr x9, [%0]\nadd x9, x9, #1\nstr x9, [%0]\n") :: "r"(&m) : "x9", "memory");) }
/* throughput: eight independent operations an iteration */
static u64 thr_add(void *a) { LOOP(A("add x9,x1,#1\nadd x10,x1,#1\nadd x11,x1,#1\nadd x12,x1,#1\nadd x13,x1,#1\nadd x14,x1,#1\nadd x15,x1,#1\nadd x16,x1,#1\n") __asm__ volatile("" ::: "x9", "x10", "x11", "x12", "x13", "x14", "x15", "x16");) }
#define V8(op, t) "" op " v0." t ",v16." t ",v17." t "\n" op " v1." t ",v16." t ",v17." t "\n" op " v2." t ",v16." t ",v17." t "\n" op " v3." t ",v16." t ",v17." t "\n" op " v4." t ",v16." t ",v17." t "\n" op " v5." t ",v16." t ",v17." t "\n" op " v6." t ",v16." t ",v17." t "\n" op " v7." t ",v16." t ",v17." t "\n"
#define VC "v0", "v1", "v2", "v3", "v4", "v5", "v6", "v7"
static u64 thr_vfadd(void *a) { LOOP(__asm__ volatile(V8("fadd", "4s") ::: VC);) }
static u64 thr_vfdiv(void *a) { LOOP(__asm__ volatile("fmov v16.4s,#1.5\nfmov v17.4s,#1.25\n" V8("fdiv", "4s") ::: VC, "v16", "v17");) }
static u64 thr_load(void *a) { LOOP(__asm__ volatile("ldr q0,[%0]\nldr q1,[%0,#16]\nldr q2,[%0,#32]\nldr q3,[%0,#48]\nldr q4,[%0,#64]\nldr q5,[%0,#80]\nldr q6,[%0,#96]\nldr q7,[%0,#112]\n" :: "r"(a) : VC);) }
static u64 thr_store(void *a) { LOOP(__asm__ volatile("str q0,[%0]\nstr q0,[%0,#16]\nstr q0,[%0,#32]\nstr q0,[%0,#48]\nstr q0,[%0,#64]\nstr q0,[%0,#80]\nstr q0,[%0,#96]\nstr q0,[%0,#112]\n" :: "r"(a) : "memory");) }
/* eight loads and four stores: each kind has units of its own, but they share the ones that work out addresses */
static u64 thr_both(void *a) { LOOP(__asm__ volatile("ldr q0,[%0]\nstr q16,[%0,#2048]\nldr q1,[%0,#16]\nldr q2,[%0,#32]\nstr q17,[%0,#2064]\nldr q3,[%0,#48]\nldr q4,[%0,#64]\nstr q18,[%0,#2080]\nldr q5,[%0,#80]\nldr q6,[%0,#96]\nstr q19,[%0,#2096]\nldr q7,[%0,#112]\n" :: "r"(a) : VC, "memory");) }
static u64 thr_nop(void *a) { LOOP(__asm__ volatile(R8("nop\nnop\nnop\nnop\n"));) }
static u64 thr_sdiv(void *a) { LOOP(__asm__ volatile("mov x1,#7777\nmov x2,#7\nsdiv x9,x1,x2\nsdiv x10,x1,x2\nsdiv x11,x1,x2\nsdiv x12,x1,x2\nsdiv x13,x1,x2\nsdiv x14,x1,x2\nsdiv x15,x1,x2\nsdiv x16,x1,x2\n" ::: "x1", "x2", "x9", "x10", "x11", "x12", "x13", "x14", "x15", "x16");) }
/* one conditional branch an iteration, on a fresh random bit or on a constant one; the same instructions otherwise */
static u64 br(int random) {
  u64 s = 88172645463325252ull, c = 0;
  LOOP(s ^= s << 13; s ^= s >> 7; s ^= s << 17; u64 b = random ? s >> 40 & 1 : (s >> 40 & 1) | 1; __asm__ volatile("" :: "r"(s)); __asm__ volatile("" : "+r"(b));
       __asm__ volatile("cbz %1, 1f\nadd %0, %0, #1\n1:\n" : "+r"(c) : "r"(b));)
}
static u64 br_random(void *a) { return br(1); }
static u64 br_steady(void *a) { return br(0); }
/* a chase over `lines` places `step` bytes apart, in random order. Pointers are stored scrambled, so a prefetcher that follows
   pointers in memory can't run ahead. */
#define KEY 0x5a5a000000000000ull
typedef struct { u64 *start; } Chase;
static void *chase_make(size_t lines, size_t step) {
  char *m = aligned_alloc(16384, lines * step + 16384);
  size_t *o = malloc(lines * sizeof *o);
  u64 r = 88172645463325252ull;
  for (size_t i = 0; i < lines; i++) o[i] = i;
  for (size_t i = lines - 1; i > 0; i--) { r ^= r << 13; r ^= r >> 7; r ^= r << 17; size_t j = r % (i + 1), t = o[i]; o[i] = o[j]; o[j] = t; }
#define AT(i) (m + o[i] * step + (step >= 16384 ? (o[i] * 7 % 127) * 128 : 0))
  for (size_t i = 0; i < lines; i++) *(u64 *)AT(i) = (u64)AT((i + 1) % lines) ^ KEY;
  void *s = AT(0);
  free(o);
  return s;
}
static u64 chase(void *a) {
  u64 *p = a;
  LOOP(p = (u64 *)(*p ^ KEY); __asm__ volatile("" : "+r"(p));)
}
typedef struct { char *m; size_t bytes; } Block;
static u64 stream_read(void *a) {             /* iterations are 128-byte lines */
  Block *b = a; u64 it = 0;
  while (now() < until) for (size_t part = 0; part < b->bytes && now() < until; part += 1 << 16) {
    char *p = b->m + part, *e = p + (1 << 16);
    __asm__ volatile("1:\nldp q0,q1,[%0]\nldp q2,q3,[%0,#32]\nldp q4,q5,[%0,#64]\nldp q6,q7,[%0,#96]\nadd %0,%0,#128\ncmp %0,%1\nb.ne 1b\n" : "+r"(p) : "r"(e) : VC, "cc");
    it += (1 << 16) / 128;
  }
  return it;
}
static u64 stream_write(void *a) {
  Block *b = a; u64 it = 0;
  while (now() < until) for (size_t part = 0; part < b->bytes && now() < until; part += 1 << 16) {
    char *p = b->m + part, *e = p + (1 << 16);
    __asm__ volatile("1:\nstp q0,q1,[%0]\nstp q0,q1,[%0,#32]\nstp q0,q1,[%0,#64]\nstp q0,q1,[%0,#96]\nadd %0,%0,#128\ncmp %0,%1\nb.ne 1b\n" : "+r"(p) : "r"(e) : "cc", "memory");
    it += (1 << 16) / 128;
  }
  return it;
}
static u64 bump(void *a) { LOOP(++*(volatile u64 *)a;) }
static u64 bump_atomic(void *a) { LOOP(atomic_fetch_add_explicit((_Atomic u64 *)a, 1, memory_order_relaxed);) }
static pthread_mutex_t mu = PTHREAD_MUTEX_INITIALIZER;
static u64 lock_alone(void *a) { LOOP(pthread_mutex_lock(&mu); ++*(volatile u64 *)a; pthread_mutex_unlock(&mu);) }

/* instructions, cycles, time and energy of the calling thread, on performance cores then on efficiency cores (xnu's sys/resource_private.h) */
extern int thread_selfcounts(uint32_t type, void *buf, size_t size);
typedef struct { u64 ins, cyc, user, sys, nj; } Counts;         /* user and sys in the clock's own ticks */
static void counts(Counts c[2]) {
  usleep(1);                                                    /* the energy is only added up when a thread leaves its core: without this, reads are up to 2 ms of work late */
  if (!thread_selfcounts(6, c, 2 * sizeof *c)) return;
  u64 a[4] = {0}; memset(c, 0, 2 * sizeof *c);                  /* a system without the energy: the rest as before */
  thread_selfcounts(2, a, sizeof a); c[0].ins = a[0]; c[0].cyc = a[1]; c[1].ins = a[2]; c[1].cyc = a[3];
}
typedef struct { const char *name; u64 (*f)(void *); void *arg; } Job;
static pthread_mutex_t say = PTHREAD_MUTEX_INITIALIZER;
static void *start(void *v) {
  Job *j = v; uint64_t tid; pthread_threadid_np(0, &tid);
  pthread_set_qos_class_self_np(slow_ ? QOS_CLASS_BACKGROUND : QOS_CLASS_USER_INTERACTIVE, 0);
  Counts a[2] = {0}, b[2] = {0};
  counts(a);
  u64 n = j->f(j->arg);
  counts(b);
#define D(i, k) (b[i].k - a[i].k)
  pthread_mutex_lock(&say); printf("P %s %llu %llu %llu %llu %llu %llu %llu %llu %llu %llu\n", j->name, tid, n, D(0, ins), D(0, cyc), D(1, ins), D(1, cyc), D(0, nj), D(1, nj), D(0, user) + D(0, sys), D(1, user) + D(1, sys)); pthread_mutex_unlock(&say);
  return 0;
}
static void go(const char *name, u64 (*f)(void *), void **args, int n) {
  pthread_t t[8]; Job j[8];
  until = now() + (u64)(ms_ * 1e6);
  for (int i = 0; i < n; i++) { j[i] = (Job){name, f, args ? args[i] : 0}; pthread_create(&t[i], 0, start, &j[i]); }
  for (int i = 0; i < n; i++) pthread_join(t[i], 0);
}
/* the same chase in tries of a tenth of a millisecond, on a performance core throughout. Only the quickest is printed: in a longer one, another program's
   work or an interrupt has pushed some of the lines out */
static void *tries(void *v) {
  Job *j = v; u64 *p = j->arg, best[2] = {0}, a[4], b[4], end = now() + (u64)(ms_ * 1e6); enum { TURNS = 80000 };
  pthread_set_qos_class_self_np(QOS_CLASS_USER_INTERACTIVE, 0);
  do {
    thread_selfcounts(2, a, sizeof a);
    for (int i = 0; i < TURNS; i++) { p = (u64 *)(*p ^ KEY); __asm__ volatile("" : "+r"(p)); }
    thread_selfcounts(2, b, sizeof b);
    if (b[2] == a[2] && (!best[1] || b[1] - a[1] < best[1])) { best[0] = b[0] - a[0]; best[1] = b[1] - a[1]; }
  } while (now() < end);
  uint64_t tid; pthread_threadid_np(0, &tid);
  if (best[1]) printf("P %s %llu %llu %llu %llu 0 0\n", j->name, tid, (u64)TURNS, best[0], best[1]);
  return 0;
}
static void quickest(const char *name, void *p) {
  pthread_t t; Job j = {name, 0, p};
  pthread_create(&t, 0, tries, &j); pthread_join(t, 0);
}
int main(int c, char **v) {
  const char *set = c > 1 ? v[1] : "all"; if (c > 2) ms_ = atof(v[2]);
  int all = !strcmp(set, "all");
#define SET(s) if (all || !strcmp(set, s))
#define ONE(f, a) { void *x_ = a; go(#f, f, &x_, 1); }
  static char small[4096] __attribute__((aligned(16384)));
  SET("core") {
    ONE(lat_add, 0) ONE(lat_mul, 0) ONE(lat_fadd, 0) ONE(lat_fmul, 0) ONE(lat_fmadd, 0) ONE(lat_vfadd, 0) ONE(lat_vfmla, 0) ONE(lat_vadd, 0)
    ONE(lat_fdiv, 0) ONE(lat_fdivs, 0) ONE(lat_fsqrt, 0) ONE(lat_sdiv, 0) ONE(lat_forward, 0) ONE(lat_forward_one, 0) ONE(thr_atomic, 0)
    ONE(thr_add, 0) ONE(thr_vfadd, 0) ONE(thr_vfdiv, 0) ONE(thr_load, small) ONE(thr_store, small) ONE(thr_both, small) ONE(thr_nop, 0) ONE(thr_sdiv, 0)
    ONE(br_random, 0) ONE(br_steady, 0) ONE(lock_alone, small)
  }
  /* small enough for the first cache whatever the pages: only the look-up differs */
  SET("near") {
    static const struct { const char *name; size_t lines, step; } k[] = {{"near_lines", 512, 128}, {"near_pages", 400, 16384}};
    for (size_t i = 0; i < sizeof k / sizeof *k; i++) { void *p = chase_make(k[i].lines, k[i].step); quickest(k[i].name, p); }
  }
  SET("memory") {
    static const struct { const char *name; size_t bytes, step; } k[] = {
      {"chase_64K", 64 << 10, 128}, {"chase_1M", 1 << 20, 128}, {"chase_2M", 2 << 20, 128}, {"chase_4M", 4 << 20, 128}, {"chase_8M", 8 << 20, 128}, {"chase_64M", 64 << 20, 128},
      {"pages_2500", 2500 * 16384, 16384}, {"pages_8000", 8000 * 16384, 16384}};
    for (size_t i = 0; i < sizeof k / sizeof *k; i++) { void *p = chase_make(k[i].bytes / k[i].step, k[i].step); go(k[i].name, chase, &p, 1); }
    static const struct { const char *name; size_t bytes; } s[] = {{"64K", 64 << 10}, {"4M", 4 << 20}, {"128M", 128 << 20}};
    static char nm[6][32];
    for (int i = 0; i < 3; i++) {
      Block b = {aligned_alloc(16384, s[i].bytes), s[i].bytes}; memset(b.m, 1, b.bytes); void *p = &b;
      snprintf(nm[i * 2], 32, "read_%s", s[i].name); go(nm[i * 2], stream_read, &p, 1);
      snprintf(nm[i * 2 + 1], 32, "write_%s", s[i].name); go(nm[i * 2 + 1], stream_write, &p, 1);
      free(b.m);
    }
  }
  SET("shared") {
    Block b[4]; void *p[4];
    for (int i = 0; i < 4; i++) { b[i].bytes = 32 << 20; b[i].m = aligned_alloc(16384, b[i].bytes); memset(b[i].m, 1, b[i].bytes); p[i] = &b[i]; }
    go("read4_32M", stream_read, p, 4); go("write4_32M", stream_write, p, 4);
    static u64 far[4 * 64] __attribute__((aligned(16384))), near[4] __attribute__((aligned(128)));
    void *f[4], *n[4]; for (int i = 0; i < 4; i++) { f[i] = &far[i * 64]; n[i] = &near[i]; }
    go("bump_apart", bump, f, 4); go("bump_together", bump, n, 4); go("atomic_apart", bump_atomic, f, 4); go("atomic_together", bump_atomic, n, 4);
    void *same[4] = {near, near, near, near}; go("atomic_same", bump_atomic, same, 4);
  }
  return 0;
}
