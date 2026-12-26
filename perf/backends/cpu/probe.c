/* probe.c: what an instrumented build calls at every load and store (the hooks Clang's -fsanitize=thread inserts, given our own bodies).
   It plays the addresses through simulated caches of this chip's sizes and notes, for each place in the code, which level served it,
   how often another thread had just written the line, and whether the two threads used the same bytes of it.
   A long program is watched whole for a while, then in stretches with gaps between them, so that its later parts are seen too. With
   PERF_PROBE_WATCH="lo-hi,..." (addresses in this file) it looks at nothing until the program gets to one of those places.
   It stops the program once it has seen enough. Built with PROBE_MS, L1_KB, L2_KB. */
#include <pthread.h>
#include <stdatomic.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#include <unistd.h>
#include <mach-o/dyld.h>
typedef uint64_t u64; typedef uint32_t u32; typedef uint8_t u8;
#define NOSAN __attribute__((no_sanitize("thread")))
#define LINE 7
#define L1W 8
#define L1S (L1_KB * 1024 / 128 / L1W)
#define L2W 16
#define L2S (L2_KB * 1024 / 128 / L2W)
#define PCS 4096
typedef unsigned __int128 Bits;
typedef struct { u64 pc, n, l1, l2, false_, true_, forward, writes, atomics, bytes, seq; int64_t last; } Place;
typedef struct Th { u64 l1[L1S][L1W]; Place p[PCS]; struct { u64 a, at; } recent[256]; u64 clock, gap, stretch, warm; Place unseen; int id; } Th;
#define WHOLE_MS 500            /* its own time for which a thread is watched without gaps */
#define GAP (4 << 20)           /* accesses that then go by unwatched */
#define STRETCH (1 << 20)       /* and that are watched after them, */
#define WARM (300 << 10)        /* the first of these only to bring the caches up to date */
#define STANDS ((GAP + STRETCH) / (STRETCH - WARM))     /* each counted one stands for this many */
static struct { u64 lo, hi; atomic_int left; } watch[64];
static int watches;
static u64 watch_lo, watch_hi;          /* all of them lie between these */
static atomic_int looking;              /* threads in a stretch */
static u64 l2[L2S][L2W];
#define LINES (1 << 18)
static struct { Bits used[8]; u64 line; u32 valid, held; int writer, contested; } own[LINES];      /* used: which of the line's 128 bytes each thread has touched */
static __thread Th *me;
static Th *all[64];
static atomic_int count, over;
static _Atomic u64 touched, met[1 << 20];       /* lines used so far, and a bit for each of them: 8 GB of addresses before two share one */
u8 *probe_lo[32], *probe_hi[32]; u64 probe_reach[32], probe_under[32], probe_accesses; int probe_n;      /* a function's buffers, set by call.c */
static u64 now(void) { return clock_gettime_nsec_np(CLOCK_THREAD_CPUTIME_ID); }     /* its own time, so a busy Mac doesn't cut it short */
void probe_report(void) {
  if (atomic_exchange(&over, 1)) for (;;) pause();        /* another thread is printing, and ends the program when it has */
  int n = atomic_load(&count);
  if (n > 64) n = 64;
  printf("\n@perf touched %llu\n@perf image %llu\n", (u64)touched << LINE, (u64)_dyld_get_image_vmaddr_slide(0));
  for (int i = 0; i < n; i++) for (int k = 0; all[i] && k < PCS; k++) {
    Place *p = &all[i]->p[k];
    if (p->pc) printf("@perf place %d %llu %llu %llu %llu %llu %llu %llu %llu %llu %llu %llu\n", i, p->pc, p->n, p->l1, p->l2, p->false_, p->true_, p->forward, p->writes, p->atomics, p->bytes, p->seq);
  }
  fflush(stdout);
}
void probe_again(void) {                     /* forget the first, cold call; what is in the caches stays */
  if (me) for (int k = 0; k < PCS; k++) { u64 pc = me->p[k].pc; memset(&me->p[k], 0, sizeof me->p[k]); me->p[k].pc = pc; }
}
static int cached(u64 *set, int ways, u64 line) {           /* least recently used first out; 1 when it was there */
  int i = 0;
  while (i < ways && set[i] != line) i++;
  int hit = i < ways;
  if (!hit) i = ways - 1;
  memmove(set + 1, set, i * sizeof *set);
  set[0] = line;
  return hit;
}
static __attribute__((noinline)) void look(u64 a, int size, int write, int atomic, u64 pc) {
  if (!me) {
    me = calloc(1, sizeof *me); me->id = atomic_fetch_add(&count, 1);
    if (me->id < 64) all[me->id] = me;
  }
  Th *t = me;
  t->clock++;
  if (watches && !t->stretch) {
    if (t->gap) t->gap--;
    else for (int i = 0; i < watches; i++) if (pc > watch[i].lo && pc <= watch[i].hi && atomic_load(&watch[i].left) > 0) {
      atomic_fetch_sub(&watch[i].left, 1);
      t->stretch = STRETCH; t->warm = WARM; t->gap = GAP;
      atomic_fetch_add(&looking, 1);
      break;
    }
    if (!t->stretch) return;
  }
  if (!watches && !probe_n && !t->stretch) {
    if (t->gap) { if (!--t->gap) { t->stretch = STRETCH; t->warm = WARM; } return; }
    if ((t->clock & 65535) == 0) {
      u64 used = now();
      if (used > PROBE_MS * 1000000ull) { printf("\n@perf cut\n"); probe_report(); _exit(0); }
      if (used > WHOLE_MS * 1000000ull) { t->gap = GAP; return; }
    }
  }
  int stands = t->stretch ? STANDS : 1, warm = t->warm > 0;
  if (t->stretch && !--t->stretch && watches && atomic_fetch_sub(&looking, 1) == 1) {
    int left = 0;
    for (int i = 0; i < watches; i++) left += atomic_load(&watch[i].left) > 0;
    if (!left) { probe_report(); _exit(0); }
  }
  if (warm) t->warm--;
  probe_accesses++;
  for (int i = 0; i < probe_n; i++) if (a >= (u64)probe_lo[i] - (32 << 20) && a < (u64)probe_hi[i]) {
    if (a >= (u64)probe_lo[i]) { u64 e = a + size - (u64)probe_lo[i]; if (e > probe_reach[i]) probe_reach[i] = e; }
    else if ((u64)probe_lo[i] - a > probe_under[i]) probe_under[i] = (u64)probe_lo[i] - a;
  }
  u32 h = (u32)(pc >> 2) * 2654435761u >> 20;
  while (t->p[h].pc && t->p[h].pc != pc) h = (h + 1) & (PCS - 1);
  Place *p = warm ? &t->unseen : &t->p[h];
  p->pc = pc; p->n += stands; p->writes += write * stands; p->atomics += atomic * stands; p->bytes += size * stands;
  int64_t step = (int64_t)a - p->last;
  if (step > -1024 && step < 1024) p->seq += stands;
  p->last = a;
  u64 line = a >> LINE;
  int in1 = cached(t->l1[line % L1S], L1W, line), in2 = 1;
  u32 r = (u32)(a >> 3) * 2654435761u >> 24;
  if (!write && t->recent[r].a == a >> 3 && t->clock - t->recent[r].at < 64) p->forward += stands;
  if (write) t->recent[r].a = a >> 3, t->recent[r].at = t->clock;
  int id = t->id & 31;
  u32 o = (u32)line * 2654435761u >> 14;
  Bits bits = (((Bits)1 << size) - 1) << (a & 127);
  if (own[o].line != line) { u64 bit = 1ull << (line & 63); if (!(atomic_fetch_or(&met[line >> 6 & ((1 << 20) - 1)], bit) & bit)) touched++; own[o].line = line; own[o].valid = 1u << id; memset(own[o].used, 0, sizeof own[o].used); own[o].writer = write ? id : -1; own[o].held = 1u << id; own[o].contested = 0; }
  else {
    int lost = !(own[o].valid >> id & 1), w = own[o].writer;
    /* A line that a thread had, lost to another's write and wants back is contested. From then on each use of it may have to fetch it from
       another core: how often it does depends on who runs when, and this slow replay on a busy Mac can't tell. Data that one thread
       makes and others then read never comes back, so it isn't. */
    if (lost && w >= 0 && own[o].held >> id & 1) own[o].contested = 1;
    if (own[o].contested) {
      Bits others = 0;
      for (int k = 0; k < 8; k++) if (k != (id & 7)) others |= own[o].used[k];
      if (others & bits) p->true_ += stands; else p->false_ += stands;
      in1 = 1;
    }
    own[o].held |= 1u << id;
    if (write) own[o].valid = 1u << id, own[o].writer = id; else own[o].valid |= 1u << id;
  }
  own[o].used[id & 7] |= bits;
  if (!in1) { p->l1 += stands; in2 = cached(l2[line % L2S], L2W, line); if (!in2) p->l2 += stands; }
}
/* on the way to a watched place an access costs two comparisons */
static inline __attribute__((always_inline)) void seen(u64 a, int size, int write, int atomic, u64 pc) {
  if (__builtin_expect(watches && (pc <= watch_lo || pc > watch_hi), 0) && !atomic_load_explicit(&looking, memory_order_relaxed)) return;
  look(a, size, write, atomic, pc);
}
#define PC ((u64)__builtin_return_address(0))
#define RW(n) void __tsan_read##n(void *a) { seen((u64)a, n, 0, 0, PC); } void __tsan_write##n(void *a) { seen((u64)a, n, 1, 0, PC); } \
  void __tsan_unaligned_read##n(void *a) { seen((u64)a, n, 0, 0, PC); } void __tsan_unaligned_write##n(void *a) { seen((u64)a, n, 1, 0, PC); } \
  void __tsan_read_write##n(void *a) { seen((u64)a, n, 0, 0, PC); seen((u64)a, n, 1, 0, PC); } void __tsan_unaligned_read_write##n(void *a) { seen((u64)a, n, 0, 0, PC); seen((u64)a, n, 1, 0, PC); } \
  void __tsan_volatile_read##n(void *a) { seen((u64)a, n, 0, 0, PC); } void __tsan_volatile_write##n(void *a) { seen((u64)a, n, 1, 0, PC); }
RW(1) RW(2) RW(4) RW(8) RW(16)
void __tsan_init(void) {} void __tsan_func_entry(void *p) {} void __tsan_func_exit(void) {}
void __tsan_vptr_update(void **a, void *b) {} void __tsan_vptr_read(void **a) {}
static void many(void *a, size_t n, int w, u64 pc) { for (size_t i = 0; i < n; i += 16) seen((u64)a + i, n - i < 16 ? n - i : 16, w, 0, pc); }
void *__tsan_memcpy(void *d, const void *s, size_t n) { many((void *)s, n, 0, PC); many(d, n, 1, PC); return memcpy(d, s, n); }
void *__tsan_memmove(void *d, const void *s, size_t n) { many((void *)s, n, 0, PC); many(d, n, 1, PC); return memmove(d, s, n); }
void *__tsan_memset(void *d, int c, size_t n) { many(d, n, 1, PC); return memset(d, c, n); }
#define AT(b, T) \
  T __tsan_atomic##b##_load(const volatile T *a, int o) { seen((u64)a, b / 8, 0, 1, PC); return __atomic_load_n(a, __ATOMIC_SEQ_CST); } \
  void __tsan_atomic##b##_store(volatile T *a, T v, int o) { seen((u64)a, b / 8, 1, 1, PC); __atomic_store_n(a, v, __ATOMIC_SEQ_CST); } \
  T __tsan_atomic##b##_exchange(volatile T *a, T v, int o) { seen((u64)a, b / 8, 1, 1, PC); return __atomic_exchange_n(a, v, __ATOMIC_SEQ_CST); } \
  T __tsan_atomic##b##_fetch_add(volatile T *a, T v, int o) { seen((u64)a, b / 8, 1, 1, PC); return __atomic_fetch_add(a, v, __ATOMIC_SEQ_CST); } \
  T __tsan_atomic##b##_fetch_sub(volatile T *a, T v, int o) { seen((u64)a, b / 8, 1, 1, PC); return __atomic_fetch_sub(a, v, __ATOMIC_SEQ_CST); } \
  T __tsan_atomic##b##_fetch_and(volatile T *a, T v, int o) { seen((u64)a, b / 8, 1, 1, PC); return __atomic_fetch_and(a, v, __ATOMIC_SEQ_CST); } \
  T __tsan_atomic##b##_fetch_or(volatile T *a, T v, int o) { seen((u64)a, b / 8, 1, 1, PC); return __atomic_fetch_or(a, v, __ATOMIC_SEQ_CST); } \
  T __tsan_atomic##b##_fetch_xor(volatile T *a, T v, int o) { seen((u64)a, b / 8, 1, 1, PC); return __atomic_fetch_xor(a, v, __ATOMIC_SEQ_CST); } \
  int __tsan_atomic##b##_compare_exchange_strong(volatile T *a, T *c, T v, int o, int f) { seen((u64)a, b / 8, 1, 1, PC); return __atomic_compare_exchange_n(a, c, v, 0, __ATOMIC_SEQ_CST, __ATOMIC_SEQ_CST); } \
  int __tsan_atomic##b##_compare_exchange_weak(volatile T *a, T *c, T v, int o, int f) { seen((u64)a, b / 8, 1, 1, PC); return __atomic_compare_exchange_n(a, c, v, 1, __ATOMIC_SEQ_CST, __ATOMIC_SEQ_CST); } \
  T __tsan_atomic##b##_compare_exchange_val(volatile T *a, T c, T v, int o, int f) { seen((u64)a, b / 8, 1, 1, PC); __atomic_compare_exchange_n(a, &c, v, 0, __ATOMIC_SEQ_CST, __ATOMIC_SEQ_CST); return c; }
AT(8, u8) AT(16, uint16_t) AT(32, u32) AT(64, u64)
void __tsan_atomic_thread_fence(int o) { atomic_thread_fence(memory_order_seq_cst); } void __tsan_atomic_signal_fence(int o) {}
__attribute__((constructor)) static void start(void) {
  const char *s = getenv("PERF_PROBE_WATCH");
  u64 slide = (u64)_dyld_get_image_vmaddr_slide(0);
  for (char *e; s && *s && watches < 64; s = *e == ',' ? e + 1 : e) {
    u64 lo = strtoull(s, &e, 0);
    if (*e != '-') break;
    watch[watches].lo = lo + slide; watch[watches].hi = strtoull(e + 1, &e, 0) + slide; watch[watches].left = 8;
    if (!watches || watch[watches].lo < watch_lo) watch_lo = watch[watches].lo;
    if (watch[watches].hi > watch_hi) watch_hi = watch[watches].hi;
    watches++;
  }
  atexit(probe_report);
}
