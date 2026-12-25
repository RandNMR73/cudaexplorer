/* watch.c: which data a program touches. The program is built with the hooks that Clang's, rustc's and swiftc's -sanitize=thread put before every load and
   store; this library gives them its own bodies. It keeps each access (address, bytes, place in the code, time), every block of memory asked for with the
   calls that led to it, and the stack frames that were touched. replay.c reads what it writes. Nothing here changes where the program's data lies.

   A thread's accesses are kept in stretches of a million. When there is no room left, every second stretch is let go and from then on one in two, one in four
   and so on is kept, spread evenly over the run however long it is. LAYOUT_OUT: the folder to write to. LAYOUT_ROOM: stretches kept. LAYOUT_SECONDS: when to stop. */
#include <errno.h>
#include <fcntl.h>
#include <mach-o/dyld.h>
#include <malloc/malloc.h>
#include <pthread.h>
#include <stdatomic.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mman.h>
#include <time.h>
#include <unistd.h>
#include "trace.h"
#define RARE(x) __builtin_expect(!!(x), 0)
#define DEPTH 1024
#define THREADS 256
#define EVENTS (12u << 20)
#define STACKS 65536
typedef struct { u64 fp, sp; u32 pc; _Atomic u32 told; } Frame;
typedef struct Chunk { struct Chunk *next; u32 thread; u64 index; u32 count; Rec *r; } Chunk;
typedef struct { Rec *p, *end; u64 gap, index; Chunk *c; int id, depth, firsts, busy; u64 lo, hi; Frame f[DEPTH]; u32 first[6]; } Th;
static __thread Th *me;
static pthread_key_t slot;                      /* the same for the calls below: reading `me` the first time on a thread asks for memory itself */
static Th *all[THREADS];
static _Atomic int threads, over;
static pthread_mutex_t lock = PTHREAD_MUTEX_INITIALIZER;
static Chunk *done, *spare;
static u64 stride = 1, start, base, image_end, room = 16, made, limit;
static Event *events;
static _Atomic u32 nevents;
static struct { u64 key; u32 n, pc[FRAMES]; } *stacks;
static _Atomic u64 stacks_lo = ~0ull, stacks_hi;
static const char *folder;

static inline u64 ticks(void) { u64 t; __asm__ volatile("mrs %0, cntvct_el0" : "=r"(t)); return t; }
static void *room_for(u64 n) { void *p = mmap(0, n, PROT_READ | PROT_WRITE, MAP_ANON | MAP_PRIVATE, -1, 0); if (p == MAP_FAILED) { write(2, "layout: out of memory\n", 22); _exit(65); } return p; }
static void put(int f, const void *p, u64 n) { while (n) { ssize_t k = write(f, p, n > 1u << 30 ? 1u << 30 : n); if (k <= 0) { if (k < 0 && errno == EINTR) continue; _exit(66); } p = (const char *)p + k; n -= k; } }
static int file(const char *name) { char s[1200]; snprintf(s, sizeof s, "%s/%s", folder, name); return open(s, O_WRONLY | O_CREAT | O_TRUNC, 0600); }

static void finish(int cut) {
  if (!folder || atomic_exchange(&over, 1)) return;
  usleep(2000);                                 /* another thread may be in the middle of an access */
  pthread_mutex_lock(&lock);
  int f = file("trace.bin"), n = atomic_load(&threads);
  if (n > THREADS) n = THREADS;
  u64 total = 0;
  for (int i = 0; i < n; i++) if (all[i]) {
    Th *t = all[i];
    if (t->c) { t->c->count = t->p - t->c->r; t->c->next = done; done = t->c; total += t->index * STRETCH + t->c->count; }
    else total += t->index * STRETCH + (STRETCH - t->gap);
  }
  for (Chunk *c = done; c; c = c->next) if (c->count && c->index % stride == 0) { Head h = {c->thread, c->count, c->index}; put(f, &h, sizeof h); put(f, c->r, c->count * sizeof(Rec)); }
  close(f);
  u32 ne = atomic_load(&nevents);
  f = file("events.bin"); put(f, events, (u64)(ne > EVENTS ? EVENTS : ne) * sizeof(Event)); close(f);
  FILE *o = fdopen(file("about.txt"), "w");
  fprintf(o, "total %llu\nstride %llu\ncut %d\nlost %u\nbase %llu\nticks %llu\n", total, stride, cut, ne > EVENTS ? ne - EVENTS : 0, base, ticks() - start);
  for (int i = 0; i < n; i++) if (all[i]) { fprintf(o, "thread %d", i); for (int k = 0; k < all[i]->firsts; k++) fprintf(o, " %u", all[i]->first[k]); fprintf(o, "\n"); }
  for (u32 i = 0; i < STACKS; i++) if (stacks[i].key) { fprintf(o, "stack %u", i); for (u32 k = 0; k < stacks[i].n; k++) fprintf(o, " %u", stacks[i].pc[k]); fprintf(o, "\n"); }
  fclose(o);
}
static void ended(void) { finish(0); }

static void begin(void) {                       /* once, under the lock */
  if (start) return;
  const struct mach_header_64 *h = (void *)_dyld_get_image_header(0);
  base = (u64)h;
  const struct load_command *c = (void *)(h + 1);
  for (u32 i = 0; i < h->ncmds; i++, c = (void *)((char *)c + c->cmdsize)) if (c->cmd == LC_SEGMENT_64) {
    const struct segment_command_64 *s = (void *)c;
    if (!strcmp(s->segname, "__TEXT")) image_end = base + s->vmsize;
  }
  folder = getenv("LAYOUT_OUT");
  if (getenv("LAYOUT_ROOM")) room = strtoull(getenv("LAYOUT_ROOM"), 0, 0);
  if (getenv("LAYOUT_STRIDE")) stride = strtoull(getenv("LAYOUT_STRIDE"), 0, 0);
  limit = (getenv("LAYOUT_SECONDS") ? strtoull(getenv("LAYOUT_SECONDS"), 0, 0) : 60) * 1000000000ull;
  events = room_for((u64)EVENTS * sizeof(Event));
  stacks = room_for(STACKS * sizeof *stacks);
  atexit(ended);
  pthread_key_create(&slot, 0);
  start = ticks();
}

static Chunk *chunk(Th *t) {                    /* a place for the thread's next stretch, or none when this one is left out */
  if (t->index % stride) return 0;
  if (!spare && made >= room && done) {         /* thin out: half of what is kept goes */
    stride *= 2;
    Chunk **p = &done;
    while (*p) { Chunk *c = *p; if (c->index % stride) { *p = c->next; c->next = spare; spare = c; } else p = &c->next; }
    if (t->index % stride) return 0;
  }
  Chunk *c = spare;
  if (c) spare = c->next;
  else { c = calloc(1, sizeof *c); c->r = room_for((u64)STRETCH * sizeof(Rec)); made++; }
  c->thread = t->id; c->index = t->index; c->count = 0;
  return c;
}
static __attribute__((noinline)) void turn(Th *t) {             /* a stretch is full, or one that was left out is over */
  if (atomic_load(&over)) { t->gap = ~0ull; return; }
  if (clock_gettime_nsec_np(CLOCK_PROCESS_CPUTIME_ID) > limit) { finish(1); _exit(0); }
  pthread_mutex_lock(&lock);
  if (t->c) { t->c->count = STRETCH; t->c->next = done; done = t->c; }
  t->index++;
  t->c = chunk(t);
  if (t->c) { t->p = t->c->r; t->end = t->p + STRETCH; } else t->gap = STRETCH;
  pthread_mutex_unlock(&lock);
}
static __attribute__((noinline)) Th *hello(void) {
  pthread_mutex_lock(&lock);
  begin();
  Th *t = room_for(sizeof *t);
  t->id = atomic_fetch_add(&threads, 1);
  t->hi = (u64)pthread_get_stackaddr_np(pthread_self()); t->lo = t->hi - pthread_get_stacksize_np(pthread_self());
  if (t->lo < stacks_lo) stacks_lo = t->lo;
  if (t->hi > stacks_hi) stacks_hi = t->hi;
  if (t->id < THREADS && folder) all[t->id] = t; else t->gap = ~0ull;
  if (!t->gap) { t->c = chunk(t); if (t->c) { t->p = t->c->r; t->end = t->p + STRETCH; } else t->gap = STRETCH; }
  pthread_mutex_unlock(&lock);
  pthread_setspecific(slot, t);
  return me = t;
}

static void event(u64 addr, u64 size, u64 more, int kind, int thread) {
  if (RARE(atomic_load_explicit(&over, memory_order_relaxed))) return;
  u32 i = atomic_fetch_add_explicit(&nevents, 1, memory_order_relaxed);
  if (i < EVENTS) events[i] = (Event){addr, size, more, (u32)(ticks() - start), (u16)thread, (u16)kind};
  else if (i > 0xf0000000u) atomic_store(&nevents, EVENTS + 1);
}
/* The frame an address of a stack is in, told once for each time the function is entered */
static __attribute__((noinline)) void on_stack(Th *t, u64 a) {
  if (a < t->lo || a >= t->hi) {
    int n = atomic_load(&threads), i = 0;
    for (; i < n && i < THREADS; i++) if (all[i] && a >= all[i]->lo && a < all[i]->hi) break;
    if (i == n || i == THREADS) return;
    t = all[i];
  }
  for (int d = (t->depth > DEPTH ? DEPTH : t->depth) - 1; d >= 0; d--) {
    Frame *f = &t->f[d];
    if (a < f->sp || a >= f->fp + 16) continue;
    if (!atomic_load_explicit(&f->told, memory_order_relaxed) && !atomic_exchange(&f->told, 1)) event(f->sp, f->fp + 16 - f->sp, (u64)f->pc | (f->fp - f->sp) << 32, FRAME, t->id);
    return;
  }
}
static inline __attribute__((always_inline)) void seen(u64 a, u64 n, int w, int at, u64 pc) {
  Th *t = me;
  if (RARE(!t)) t = hello();
  if (t->gap) { if (RARE(!--t->gap)) turn(t); return; }
  if (RARE(a >= stacks_lo && a < stacks_hi)) on_stack(t, a);
  *t->p++ = (Rec){PLACE(a, n, w, at), (u32)(pc - base), (u32)(ticks() - start)};
  if (RARE(t->p == t->end)) turn(t);
}
static void many(u64 a, u64 n, int w, u64 pc) { while (n) { u64 k = 128 - (a & 127); if (k > n) k = n; seen(a, k, w, 0, pc); a += k; n -= k; } }

/* ---- the hooks */
#define PC ((u64)__builtin_return_address(0))
/* The compiler calls two sets of hooks before a load or store. ThreadSanitizer's leave out an access to the stack when nobody else is given its very address; the coverage ones leave out nothing.
   In C and C++ the coverage pass comes first, and being handed every address there makes the first set complete: those record. In Rust and Swift it comes after, so there (-DCOVERAGE) the coverage hooks do. */
#ifdef COVERAGE
#define TS(a, n, w)
#define CV(a, n, w) seen((u64)(a), n, w, 0, PC);
#else
#define TS(a, n, w) seen((u64)(a), n, w, 0, PC);
#define CV(a, n, w)
#endif
#define RW(n) void __tsan_read##n(void *a) { TS(a, n, 0) } void __tsan_write##n(void *a) { TS(a, n, 1) } \
  void __tsan_unaligned_read##n(void *a) { TS(a, n, 0) } void __tsan_unaligned_write##n(void *a) { TS(a, n, 1) } \
  void __tsan_read_write##n(void *a) { TS(a, n, 0) TS(a, n, 1) } void __tsan_unaligned_read_write##n(void *a) { TS(a, n, 0) TS(a, n, 1) } \
  void __tsan_volatile_read##n(void *a) { TS(a, n, 0) } void __tsan_volatile_write##n(void *a) { TS(a, n, 1) } \
  void __tsan_unaligned_volatile_read##n(void *a) { TS(a, n, 0) } void __tsan_unaligned_volatile_write##n(void *a) { TS(a, n, 1) }
#define COV(n) void __sanitizer_cov_load##n(void *a) { CV(a, n, 0) } void __sanitizer_cov_store##n(void *a) { CV(a, n, 1) }
COV(1) COV(2) COV(4) COV(8) COV(16)
RW(1) RW(2) RW(4) RW(8) RW(16)
void __tsan_read_range(void *a, u64 n) { many((u64)a, n, 0, PC); } void __tsan_write_range(void *a, u64 n) { many((u64)a, n, 1, PC); }
void __tsan_init(void) { if (!me) hello(); }
void __tsan_vptr_update(void **a, void *b) { TS(a, 8, 1) } void __tsan_vptr_read(void **a) { TS(a, 8, 0) }
void __tsan_external_read(void *a, void *c, void *tag) {} void __tsan_external_write(void *a, void *c, void *tag) {}      /* Swift's: a whole struct is about to be used */
void __tsan_ignore_thread_begin(void) {} void __tsan_ignore_thread_end(void) {}
void *__tsan_memcpy(void *d, const void *s, size_t n) { many((u64)s, n, 0, PC); many((u64)d, n, 1, PC); return memcpy(d, s, n); }
void *__tsan_memmove(void *d, const void *s, size_t n) { many((u64)s, n, 0, PC); many((u64)d, n, 1, PC); return memmove(d, s, n); }
void *__tsan_memset(void *d, int c, size_t n) { many((u64)d, n, 1, PC); return memset(d, c, n); }
void __tsan_func_entry(void *from) {
  Th *t = me;
  if (RARE(!t)) t = hello();
  u64 fp = (u64)__builtin_frame_address(1), sp = (u64)__builtin_frame_address(0) + 16;
  while (t->depth && t->depth <= DEPTH && t->f[t->depth - 1].sp < sp) t->depth--;         /* left by an exception or longjmp */
  if (t->depth < DEPTH) { Frame *f = &t->f[t->depth]; f->fp = fp; f->sp = sp; f->pc = (u32)(PC - base); atomic_store_explicit(&f->told, 0, memory_order_release); }
  t->depth++;
  if (t->firsts < 6) t->first[t->firsts++] = (u32)(PC - base);
}
void __tsan_func_exit(void) { if (me && me->depth) me->depth--; }
/* put into the source around one loop, to ask whether its turns depend on each other: 1 it begins, 2 a turn begins, 3 it is over */
void layout_mark(int kind) {
  Th *t = me;
  if (RARE(!t)) t = hello();
  if (kind == 1) event((u64)__builtin_frame_address(0) + 16, 0, 0, MARK, t->id);
  seen((u64)kind, 1, 0, 0, PC);
}
void layout_keep(const volatile void *x) { __asm__ volatile("" : : "r"(x) : "memory"); }
#define S __ATOMIC_SEQ_CST
#define OP(b, T, name) T __tsan_atomic##b##_##name(volatile T *a, T v, int o) { seen((u64)a, b / 8, 1, 1, PC); return __atomic_##name(a, v, S); }
#define AT(b, T) \
  T __tsan_atomic##b##_load(const volatile T *a, int o) { seen((u64)a, b / 8, 0, 1, PC); return __atomic_load_n(a, S); } \
  void __tsan_atomic##b##_store(volatile T *a, T v, int o) { seen((u64)a, b / 8, 1, 1, PC); __atomic_store_n(a, v, S); } \
  T __tsan_atomic##b##_exchange(volatile T *a, T v, int o) { seen((u64)a, b / 8, 1, 1, PC); return __atomic_exchange_n(a, v, S); } \
  OP(b, T, fetch_add) OP(b, T, fetch_sub) OP(b, T, fetch_and) OP(b, T, fetch_or) OP(b, T, fetch_xor) OP(b, T, fetch_nand) \
  int __tsan_atomic##b##_compare_exchange_strong(volatile T *a, T *c, T v, int o, int f) { seen((u64)a, b / 8, 1, 1, PC); return __atomic_compare_exchange_n(a, c, v, 0, S, S); } \
  int __tsan_atomic##b##_compare_exchange_weak(volatile T *a, T *c, T v, int o, int f) { seen((u64)a, b / 8, 1, 1, PC); return __atomic_compare_exchange_n(a, c, v, 0, S, S); } \
  T __tsan_atomic##b##_compare_exchange_val(volatile T *a, T c, T v, int o, int f) { seen((u64)a, b / 8, 1, 1, PC); __atomic_compare_exchange_n(a, &c, v, 0, S, S); return c; }
AT(8, u8) AT(16, u16) AT(32, u32) AT(64, u64)
void __tsan_atomic_thread_fence(int o) { atomic_thread_fence(memory_order_seq_cst); } void __tsan_atomic_signal_fence(int o) {}

/* ---- blocks of memory, and who asked for them */
static u32 stack_of(u64 fp) {
  Th *t = pthread_getspecific(slot);
  u32 pc[FRAMES], n = 0;
  u64 key = 1469598103934665603ull;
  for (int i = 0; i < 40 && n < FRAMES && fp >= t->lo && fp + 16 <= t->hi && !(fp & 7); i++) {
    u64 ret = ((u64 *)fp)[1] & 0x7fffffffffffull, up = ((u64 *)fp)[0];
    if (ret >= base && ret < image_end) { pc[n++] = (u32)(ret - base); key = (key ^ ret) * 1099511628211ull; }
    if (up <= fp) break;
    fp = up;
  }
  key |= 1;
  for (u32 h = key >> 40 & (STACKS - 1), i = 0; i < STACKS; i++, h = (h + 1) & (STACKS - 1)) {
    if (stacks[h].key == key) return h;
    if (stacks[h].key) continue;
    pthread_mutex_lock(&lock);
    int mine = !stacks[h].key;
    if (mine) { stacks[h].n = n; memcpy(stacks[h].pc, pc, n * 4); atomic_thread_fence(memory_order_seq_cst); stacks[h].key = key; }
    pthread_mutex_unlock(&lock);
    if (mine || stacks[h].key == key) return h;
  }
  return STACKS - 1;
}
static __attribute__((noinline)) void got(void *p, u64 n, int kind, u64 fp) {
  Th *t = p && start ? pthread_getspecific(slot) : 0;
  if (!t || t->busy || atomic_load(&over)) return;     /* none yet: a thread's own code hasn't begun */
  t->busy = 1;
  event((u64)p, n, stack_of(fp), kind, t->id);
  t->busy = 0;
}
static void gone(void *p) { Th *t = p && start ? pthread_getspecific(slot) : 0; if (t && !t->busy) event((u64)p, 0, 0, FREE, t->id); }
#define FP ((u64)__builtin_frame_address(0))
#define INTER(new, old) __attribute__((used, section("__DATA,__interpose"))) static struct { const void *a, *b; } inter_##new = {(void *)new, (void *)old};
static void *w_malloc(size_t n) { void *p = malloc(n); got(p, n, ALLOC, FP); return p; }
static void *w_calloc(size_t k, size_t n) { void *p = calloc(k, n); got(p, k * n, ALLOC, FP); return p; }
static void *w_realloc(void *q, size_t n) { gone(q); void *p = realloc(q, n); got(p, n, ALLOC, FP); return p; }
static void *w_valloc(size_t n) { void *p = valloc(n); got(p, n, ALLOC, FP); return p; }
static void *w_aligned(size_t a, size_t n) { void *p = aligned_alloc(a, n); got(p, n, ALLOC, FP); return p; }
static int w_posix(void **o, size_t a, size_t n) { int r = posix_memalign(o, a, n); if (!r) got(*o, n, ALLOC, FP); return r; }
static void w_free(void *p) { gone(p); free(p); }
static void *w_mmap(void *a, size_t n, int prot, int flags, int f, off_t at) { void *p = mmap(a, n, prot, flags, f, at); if (p != MAP_FAILED) got(p, n, MAPPED, FP); return p; }
INTER(w_malloc, malloc) INTER(w_calloc, calloc) INTER(w_realloc, realloc) INTER(w_valloc, valloc) INTER(w_aligned, aligned_alloc) INTER(w_posix, posix_memalign) INTER(w_free, free) INTER(w_mmap, mmap)
/* the same again with a type number, as newer systems' compilers and operator new call them */
#define NEWER __attribute__((weak_import)) extern
typedef unsigned long long Id;
NEWER void *malloc_type_malloc(size_t, Id); NEWER void *malloc_type_calloc(size_t, size_t, Id); NEWER void *malloc_type_realloc(void *, size_t, Id); NEWER void *malloc_type_aligned_alloc(size_t, size_t, Id);
NEWER int malloc_type_posix_memalign(void **, size_t, size_t, Id); NEWER void malloc_type_free(void *, Id);
static void *t_malloc(size_t n, Id i) { void *p = malloc_type_malloc(n, i); got(p, n, ALLOC, FP); return p; }
static void *t_calloc(size_t k, size_t n, Id i) { void *p = malloc_type_calloc(k, n, i); got(p, k * n, ALLOC, FP); return p; }
static void *t_realloc(void *q, size_t n, Id i) { gone(q); void *p = malloc_type_realloc(q, n, i); got(p, n, ALLOC, FP); return p; }
static void *t_aligned(size_t a, size_t n, Id i) { void *p = malloc_type_aligned_alloc(a, n, i); got(p, n, ALLOC, FP); return p; }
static int t_posix(void **o, size_t a, size_t n, Id i) { int r = malloc_type_posix_memalign(o, a, n, i); if (!r) got(*o, n, ALLOC, FP); return r; }
static void t_free(void *p, Id i) { gone(p); malloc_type_free(p, i); }
INTER(t_malloc, malloc_type_malloc) INTER(t_calloc, malloc_type_calloc) INTER(t_realloc, malloc_type_realloc) INTER(t_aligned, malloc_type_aligned_alloc) INTER(t_posix, malloc_type_posix_memalign) INTER(t_free, malloc_type_free)
