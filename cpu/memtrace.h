/* memtrace.h: what the memory map records. memory.py puts a call before every load and store of the kernel's own assembly, so each
   address is the one the instruction is about to use. Everything here is counted as it happens and nothing is sampled: per instruction,
   its strides; per thread, how many other lines it touched since it last touched this one (a Fenwick tree over time); per line, the bytes used.
   Only one thread writes each thread's state. It is put together when the kernel has returned. Needs harness.h first. */
#include <dlfcn.h>
#include <mach-o/loader.h>
#include <sched.h>
#include <stdatomic.h>
typedef uint64_t u64;
typedef struct { int row, size, kind; } Site;          /* kind: 1 reads, 2 writes, 3 both, 0 a loop's end, 4 to 6 memcpy, memset, bzero, 7 a branch, 8 not taken */
extern const Site mt_sites[];
extern const int mt_nsites;

#define STRIDES 64
#define TB 256                                         /* the picture: so many steps of time, and of each buffer */
#define AB 48
#define WINDOW 4096
#define PAGE_BITS 14
enum { R_STACK = MOST, R_STATIC, R_PAST, R_OTHER, REGIONS };
typedef struct { int64_t by; u64 times; } Stride;
typedef struct { u64 count, reads, writes, bytes, first, last, lo, hi, other, split, level[4], region[REGIONS]; Stride s[STRIDES]; int ns; } Stat;
typedef struct { u64 line; uint32_t when; uint32_t pad; u64 r[2], w[2], reads, writes; } Line;
typedef struct { u64 line; u64 r[2], w[2], reads, writes; uint32_t phase; int row[4]; } Shared;
typedef struct { uint32_t reads, writes, l1, l2, first; } Cell;   /* l1: past the first cache; l2: past the second; first: never touched before */
typedef struct { u64 at, addr; int64_t far; int site; } Seen;
/* every access in full, for the cache simulator: only when built with MT_RAW, the most there may be. `group` orders the stretches where one thread is alone and where several run */
typedef struct { u64 at, addr; uint32_t size, site, group, how; } Raw;                       /* how: 1 reads, 2 writes, 3 both; 4 more in the call that only fills the caches; the thread from bit 8 */
#ifndef MT_RAW
#define MT_RAW 0
#endif
typedef struct Thread {
  struct Thread *next;
  int id, main;
  u64 stack_lo, stack_hi, accesses, touches, width;    /* width: accesses in one step of the picture, doubled when it is full */
  Stat *stat;
  Line *lines; uint32_t nlines, room, *slot, mask;     /* slot: a hash from line to its place in lines */
  uint32_t *tree, *who, cap, now; int32_t recent;
  Shared *shared; uint32_t nshared, sroom, *sslot, smask;
  u64 hist[40], cold;
  Cell (*grid)[AB][TB];
  Seen *seen; uint32_t nseen;
  Raw *raw; u64 nraw;
} Thread;

static _Atomic(Thread *) mt_threads;
static _Atomic int mt_ids, mt_live, mt_on;
static _Atomic uint32_t mt_phase;
static _Atomic uint64_t mt_raws;
static int mt_filling;
static __thread Thread *mt_me;
static u64 mt_line_bits = 7, mt_l1, mt_l2, mt_from, mt_count, mt_deadline, mt_lo[MOST], mt_hi[MOST], mt_past[MOST], mt_image_lo, mt_image_hi;
static int mt_np, mt_cut;
static pthread_t mt_first;

static void *mt_new(size_t bytes) {
  void *p = calloc(1, bytes);
  if (!p) { fprintf(stderr, "memory map: out of memory\n"); _exit(65); }
  return p;
}
/* the first thread's branches in order: twice its row, and 1 more when it fell through: only with MT_PATH, the most there may be */
#ifndef MT_PATH
#define MT_PATH 0
#endif
static uint32_t *mt_path, mt_npath;
static u64 mt_hash(u64 x) { x *= 0x9e3779b97f4a7c15ull; return x ^ (x >> 29); }

static Thread *mt_start(void) {
  Thread *t = mt_new(sizeof *t);
  t->main = pthread_equal(pthread_self(), mt_first);
  t->id = t->main ? 0 : atomic_fetch_add(&mt_ids, 1) + 1;
  t->stack_hi = (u64)pthread_get_stackaddr_np(pthread_self());
  t->stack_lo = t->stack_hi - pthread_get_stacksize_np(pthread_self());
  t->stat = mt_new(sizeof(Stat) * mt_nsites);
  t->room = 1024; t->lines = mt_new(sizeof(Line) * t->room);
  t->mask = 4095; t->slot = mt_new(4 * (t->mask + 1));
  t->cap = 1 << 16; t->tree = mt_new(4 * (t->cap + 1)); t->who = mt_new(4 * (t->cap + 1));
  t->recent = -1; t->width = 1;
  t->sroom = 256; t->shared = mt_new(sizeof(Shared) * t->sroom); t->smask = 1023; t->sslot = mt_new(4 * (t->smask + 1));
  t->grid = mt_new(sizeof(Cell) * AB * TB * (MOST + 1));
  t->seen = mt_new(sizeof(Seen) * WINDOW);
  if (MT_RAW) t->raw = mt_new(sizeof(Raw) * MT_RAW);
  t->next = atomic_load(&mt_threads);
  while (!atomic_compare_exchange_weak(&mt_threads, &t->next, t)) {}
  return mt_me = t;
}

static uint32_t mt_find(Thread *t, u64 line, int *fresh) {
  uint32_t h = (uint32_t)mt_hash(line) & t->mask;
  while (t->slot[h] && t->lines[t->slot[h] - 1].line != line) h = (h + 1) & t->mask;
  if (t->slot[h]) return t->slot[h] - 1;
  *fresh = 1;
  if (t->nlines == t->room) {
    t->lines = realloc(t->lines, sizeof(Line) * (t->room *= 2));
    if (!t->lines) { fprintf(stderr, "memory map: out of memory\n"); _exit(65); }
  }
  if (t->nlines * 2 > t->mask) {
    free(t->slot); t->mask = t->mask * 2 + 1; t->slot = mt_new(4 * ((size_t)t->mask + 1));
    for (uint32_t i = 0; i < t->nlines; i++) { uint32_t g = (uint32_t)mt_hash(t->lines[i].line) & t->mask; while (t->slot[g]) g = (g + 1) & t->mask; t->slot[g] = i + 1; }
    h = (uint32_t)mt_hash(line) & t->mask; while (t->slot[h]) h = (h + 1) & t->mask;
  }
  t->lines[t->nlines] = (Line){.line = line};
  t->slot[h] = ++t->nlines;
  return t->nlines - 1;
}
static void mt_add(Thread *t, uint32_t i, int by) { for (; i <= t->cap; i += i & -i) t->tree[i] += by; }
static uint32_t mt_sum(Thread *t, uint32_t i) { uint32_t s = 0; for (; i; i -= i & -i) s += t->tree[i]; return s; }
/* Time ran out of room: the lines keep their order and get the first places again. */
static void mt_pack(Thread *t) {
  uint32_t live = 0, cap = t->cap;
  for (uint32_t i = 1; i <= cap; i++) if (t->who[i]) { uint32_t k = t->who[i]; t->who[i] = 0; t->who[++live] = k; t->lines[k - 1].when = live; }
  if (live > cap / 2) {
    t->who = realloc(t->who, 4 * ((size_t)cap * 2 + 1)); t->cap = cap * 2;
    if (!t->who) { fprintf(stderr, "memory map: out of memory\n"); _exit(65); }
    memset(t->who + cap + 1, 0, 4 * (size_t)cap);
  }
  free(t->tree); t->tree = mt_new(4 * ((size_t)t->cap + 1));
  for (uint32_t i = 1; i <= live; i++) t->tree[i] = 1;                       /* a Fenwick tree in one pass */
  for (uint32_t i = 1; i <= t->cap; i++) { uint32_t j = i + (i & -i); if (j <= t->cap) t->tree[j] += t->tree[i]; }
  t->now = live;
}
static void mt_bits(u64 m[2], unsigned at, unsigned size) { for (unsigned b = at; b < at + size; b++) m[b >> 6] |= 1ull << (b & 63); }

static void mt_share(Thread *t, u64 line, unsigned at, unsigned size, int rw, int site, uint32_t phase) {
  uint32_t h = (uint32_t)mt_hash(line * 31 + phase) & t->smask;
  while (t->sslot[h] && (t->shared[t->sslot[h] - 1].line != line || t->shared[t->sslot[h] - 1].phase != phase)) h = (h + 1) & t->smask;
  if (!t->sslot[h]) {
    if (t->nshared == t->sroom) t->shared = realloc(t->shared, sizeof(Shared) * (t->sroom *= 2));
    if (!t->shared) { fprintf(stderr, "memory map: out of memory\n"); _exit(65); }
    t->shared[t->nshared] = (Shared){.line = line, .phase = phase, .row = {-1, -1, -1, -1}};
    t->sslot[h] = ++t->nshared;
    if (t->nshared * 2 > t->smask) {
      free(t->sslot); t->smask = t->smask * 2 + 1; t->sslot = mt_new(4 * ((size_t)t->smask + 1));
      for (uint32_t i = 0; i < t->nshared; i++) { uint32_t g = (uint32_t)mt_hash(t->shared[i].line * 31 + t->shared[i].phase) & t->smask; while (t->sslot[g]) g = (g + 1) & t->smask; t->sslot[g] = i + 1; }
      h = (uint32_t)mt_hash(line * 31 + phase) & t->smask;
      while (t->shared[t->sslot[h] - 1].line != line || t->shared[t->sslot[h] - 1].phase != phase) h = (h + 1) & t->smask;
    }
  }
  Shared *s = &t->shared[t->sslot[h] - 1];
  if (rw & 1) { mt_bits(s->r, at, size); s->reads++; }
  if (rw & 2) { mt_bits(s->w, at, size); s->writes++; }
  for (int i = 0; i < 4; i++) { if (s->row[i] == mt_sites[site].row) break; if (s->row[i] < 0) { s->row[i] = mt_sites[site].row; break; } }
}

static void mt_touch(Thread *t, int site, u64 addr, u64 size, int rw) {
  if (!atomic_load_explicit(&mt_on, memory_order_relaxed) || !size) return;
  Stat *s = &t->stat[site];
  u64 at = t->accesses++;
  if (!(at & 0xfffff) && at && clock_gettime_nsec_np(CLOCK_UPTIME_RAW) > mt_deadline) { mt_cut = 1; atomic_store(&mt_on, 0); }
  if (MT_RAW && atomic_fetch_add_explicit(&mt_raws, 1, memory_order_relaxed) < MT_RAW) {
    const uint32_t alone = t->main && atomic_load_explicit(&mt_live, memory_order_relaxed) <= 0;
    t->raw[t->nraw] = (Raw){t->nraw, addr, (uint32_t)size, (uint32_t)site, atomic_load_explicit(&mt_phase, memory_order_relaxed) * 2 + !alone, (uint32_t)rw | (uint32_t)mt_filling << 2 | (uint32_t)t->id << 8};
    t->nraw++;
  }
  int region = R_OTHER, cell = 0;
  for (int i = 0; i < mt_np; i++) if (addr >= mt_lo[i] - 256 * i - 4096 && addr < mt_past[i]) {
    region = addr >= mt_lo[i] && addr + size <= mt_hi[i] ? i : R_PAST;
    break;
  }
  if (region < MOST) cell = (int)((addr - mt_lo[region]) * AB / (mt_hi[region] - mt_lo[region]));
  else if (region == R_OTHER) region = addr >= t->stack_lo && addr < t->stack_hi ? R_STACK : addr >= mt_image_lo && addr < mt_image_hi ? R_STATIC : R_OTHER;
  if (s->count) {
    int64_t by = (int64_t)(addr - s->last);
    int i = 0;
    while (i < s->ns && s->s[i].by != by) i++;
    if (i < s->ns) s->s[i].times++;
    else if (s->ns < STRIDES) s->s[s->ns++] = (Stride){by, 1};
    else s->other++;
  } else { s->first = s->lo = s->hi = addr; }
  s->last = addr; s->count++; s->bytes += size; s->region[region]++;
  if (rw & 1) s->reads++;
  if (rw & 2) s->writes++;
  if (addr < s->lo) s->lo = addr;
  if (addr + size > s->hi) s->hi = addr + size;
  /* every line it touches, most often one */
  const u64 L = 1ull << mt_line_bits, a = addr >> mt_line_bits, b = (addr + size - 1) >> mt_line_bits;
  if (b > a) s->split++;
  int worst = 0; int64_t far = 0;
  const int apart = !t->main || atomic_load_explicit(&mt_live, memory_order_relaxed) > 0;
  const uint32_t phase = apart ? atomic_load_explicit(&mt_phase, memory_order_relaxed) : 0;
  for (u64 line = a; line <= b; line++) {
    unsigned from = line == a ? (unsigned)(addr & (L - 1)) : 0, to = line == b ? (unsigned)((addr + size - 1) & (L - 1)) + 1 : (unsigned)L;
    int fresh = 0, level;
    uint32_t k = mt_find(t, line, &fresh);
    int64_t d = 0;
    if ((int32_t)k != t->recent) {
      if (t->now == t->cap) mt_pack(t);
      if (fresh) { d = -1; t->cold++; }
      else {
        uint32_t w = t->lines[k].when;
        d = (t->nlines - mt_sum(t, w));
        mt_add(t, w, -1); t->who[w] = 0;
      }
      t->lines[k].when = ++t->now; t->who[t->now] = k + 1; mt_add(t, t->now, 1);
      t->recent = (int32_t)k;
    }
    Line *l = &t->lines[k];
    if (rw & 1) { mt_bits(l->r, from, to - from); l->reads++; }
    if (rw & 2) { mt_bits(l->w, from, to - from); l->writes++; }
    if (d >= 0) t->hist[d ? 64 - __builtin_clzll((u64)d) : 0]++;
    level = d < 0 ? 3 : (u64)d < mt_l1 ? 0 : (u64)d < mt_l2 ? 1 : 2;
    s->level[level]++; t->touches++;
    if (level > worst) worst = level;
    if (d < 0) far = -1; else if (far >= 0 && d > far) far = d;
    if (apart) mt_share(t, line, from, to - from, rw, site, phase);
  }
  /* the picture */
  while (at / t->width >= TB) {
    for (int r = 0; r <= MOST; r++) for (int y = 0; y < AB; y++) {
      Cell *c = t->grid[r][y];
      for (int x = 0; x < TB / 2; x++) c[x] = (Cell){c[2 * x].reads + c[2 * x + 1].reads, c[2 * x].writes + c[2 * x + 1].writes, c[2 * x].l1 + c[2 * x + 1].l1, c[2 * x].l2 + c[2 * x + 1].l2, c[2 * x].first + c[2 * x + 1].first};
      memset(c + TB / 2, 0, sizeof(Cell) * TB / 2);
    }
    t->width *= 2;
  }
  Cell *c = &t->grid[region < MOST ? region : MOST][cell][at / t->width];
  if (rw & 1) c->reads++;
  if (rw & 2) c->writes++;
  if (worst == 1) c->l1++;
  if (worst == 2) c->l2++;
  if (worst == 3) c->first++;
  if (at >= mt_from && at < mt_from + mt_count && t->nseen < WINDOW) t->seen[t->nseen++] = (Seen){at, addr, far, site};
}

/* from the assembly below: the address, which instruction, and the kernel's registers (x0 to x18) */
void mt_hit(u64 addr, u64 site, const u64 *x) {
  Thread *t = mt_me ? mt_me : mt_start();
  const Site *s = &mt_sites[site];
  if (s->kind >= 7) { if (t->main && mt_npath < MT_PATH && atomic_load_explicit(&mt_on, memory_order_relaxed)) mt_path[mt_npath++] = (uint32_t)s->row << 1 | (s->kind == 8); return; }
  if (s->kind == 0) { if (atomic_load_explicit(&mt_on, memory_order_relaxed)) t->stat[site].count++; return; }
  if (s->kind <= 3) { mt_touch(t, (int)site, addr, s->size, s->kind); return; }
  /* a copy or a fill in the C library: its range is known here, the size of its steps isn't, so it counts as one access a line */
  const u64 L = 1ull << mt_line_bits, n = s->kind == 6 ? x[1] : x[2];
  for (u64 done = 0; done < n;) {
    u64 step = L - ((x[0] + done) & (L - 1));
    if (step > n - done) step = n - done;
    if (s->kind == 4) mt_touch(t, (int)site, x[1] + done, step, 1);
    mt_touch(t, (int)site, x[0] + done, step, 2);
    done += step;
  }
}
/* x16: address, w17: site. Saves everything a call may change, flags included. */
__asm__(".text\n.p2align 2\n.globl _mt_enter\n_mt_enter:\n"
        "sub sp, sp, #704\n"
        "stp x0, x1, [sp]\nstp x2, x3, [sp, #16]\nstp x4, x5, [sp, #32]\nstp x6, x7, [sp, #48]\nstp x8, x9, [sp, #64]\nstp x10, x11, [sp, #80]\n"
        "stp x12, x13, [sp, #96]\nstp x14, x15, [sp, #112]\nstp x29, x30, [sp, #128]\nmrs x0, nzcv\nstr x0, [sp, #144]\n"
        "stp q0, q1, [sp, #160]\nstp q2, q3, [sp, #192]\nstp q4, q5, [sp, #224]\nstp q6, q7, [sp, #256]\nstp q8, q9, [sp, #288]\nstp q10, q11, [sp, #320]\n"
        "stp q12, q13, [sp, #352]\nstp q14, q15, [sp, #384]\nstp q16, q17, [sp, #416]\nstp q18, q19, [sp, #448]\nstp q20, q21, [sp, #480]\nstp q22, q23, [sp, #512]\n"
        "stp q24, q25, [sp, #544]\nstp q26, q27, [sp, #576]\nstp q28, q29, [sp, #608]\nstp q30, q31, [sp, #640]\n"
        "add x29, sp, #128\nmov x0, x16\nmov w1, w17\nmov x2, sp\nbl _mt_hit\n"
        "ldp q0, q1, [sp, #160]\nldp q2, q3, [sp, #192]\nldp q4, q5, [sp, #224]\nldp q6, q7, [sp, #256]\nldp q8, q9, [sp, #288]\nldp q10, q11, [sp, #320]\n"
        "ldp q12, q13, [sp, #352]\nldp q14, q15, [sp, #384]\nldp q16, q17, [sp, #416]\nldp q18, q19, [sp, #448]\nldp q20, q21, [sp, #480]\nldp q22, q23, [sp, #512]\n"
        "ldp q24, q25, [sp, #544]\nldp q26, q27, [sp, #576]\nldp q28, q29, [sp, #608]\nldp q30, q31, [sp, #640]\n"
        "ldr x0, [sp, #144]\nmsr nzcv, x0\nldp x0, x1, [sp]\nldp x2, x3, [sp, #16]\nldp x4, x5, [sp, #32]\nldp x6, x7, [sp, #48]\nldp x8, x9, [sp, #64]\n"
        "ldp x10, x11, [sp, #80]\nldp x12, x13, [sp, #96]\nldp x14, x15, [sp, #112]\nldp x29, x30, [sp, #128]\nadd sp, sp, #704\nret\n");

/* While no other thread runs, nothing the first one does can clash. A new phase starts whenever the last of them has been joined. */
void mt_joined(void) { if (atomic_fetch_sub(&mt_live, 1) == 1) atomic_fetch_add(&mt_phase, 1); }
int mt_pthread_create(pthread_t *t, const pthread_attr_t *a, void *(*f)(void *), void *x) {
  atomic_fetch_add(&mt_live, 1);
  int e = pthread_create(t, a, f, x);
  if (e) mt_joined();
  return e;
}
int mt_pthread_join(pthread_t t, void **r) { int e = pthread_join(t, r); if (!e) mt_joined(); return e; }
extern void mt_apply(size_t, void *, void *) __asm("_dispatch_apply");
void mt_dispatch_apply(size_t n, void *q, void *block) { atomic_fetch_add(&mt_live, 1); mt_apply(n, q, block); mt_joined(); }

static int mt_by_line(const void *a, const void *b) {
  const Shared *x = *(Shared *const *)a, *y = *(Shared *const *)b;
  return x->line != y->line ? (x->line < y->line ? -1 : 1) : x->phase != y->phase ? (x->phase < y->phase ? -1 : 1) : 0;
}
static int mt_u64(const void *a, const void *b) { u64 x = *(const u64 *)a, y = *(const u64 *)b; return x < y ? -1 : x > y; }
static int mt_ones(const u64 m[2]) { return __builtin_popcountll(m[0]) + __builtin_popcountll(m[1]); }
#define P(...) fprintf(f, __VA_ARGS__)
#define LL(x) ((unsigned long long)(x))

static int mt_region_of(u64 addr) {
  for (int i = 0; i < mt_np; i++) if (addr < mt_hi[i] && addr + (1ull << mt_line_bits) > mt_lo[i]) return i;
  return MOST;
}
static int mt_place(const Thread *const *ts, int nt, u64 addr) {
  int r = mt_region_of(addr);
  if (r < MOST) return r;
  for (int i = 0; i < nt; i++) if (addr >= ts[i]->stack_lo && addr < ts[i]->stack_hi) return R_STACK;
  return addr >= mt_image_lo && addr < mt_image_hi ? R_STATIC : R_OTHER;
}
/* threads share a line: every pair of (line, phase) more than one thread touched and at least one wrote */
static void mt_sharing(FILE *f, const Thread *const *ts, int nt) {
  size_t all = 0, k = 0;
  for (int i = 0; i < nt; i++) all += ts[i]->nshared;
  Shared **v = (Shared **)mt_new(sizeof(*v) * (all + 1));
  for (int i = 0; i < nt; i++) for (uint32_t j = 0; j < ts[i]->nshared; j++) { Shared *s = &ts[i]->shared[j]; s->phase = s->phase << 8 | (uint32_t)(i & 255); v[k++] = s; }   /* the thread goes in the low bits */
  qsort(v, all, sizeof *v, mt_by_line);
  size_t written = 0, falsely = 0, truly = 0, readers = 0; int first = 1;
  P("\"sharing\":[");
  for (size_t i = 0; i < all;) {
    size_t j = i; int writers = 0, clash = 0;
    while (j < all && v[j]->line == v[i]->line && v[j]->phase >> 8 == v[i]->phase >> 8) { writers += v[j]->writes > 0; j++; }
    if (j - i > 1 && writers) {
      for (size_t x = i; x < j; x++) for (size_t y = i; y < j; y++) if (x != y) for (int m = 0; m < 2; m++) clash |= (v[x]->w[m] & (v[y]->w[m] | v[y]->r[m])) != 0;
      if (writers > 1) { written++; if (clash) truly++; else falsely++; } else readers++;
      if (written + readers <= 200) {
        P("%s{\"line\":%llu,\"region\":%d,\"writers\":%d,\"same_bytes\":%s,\"threads\":[", first ? "" : ",", LL(v[i]->line), mt_place(ts, nt, v[i]->line << mt_line_bits), writers, clash ? "true" : "false");
        for (size_t x = i; x < j; x++) {
          Shared *s = v[x]; int lo = -1, hi = -1;
          for (int b = 0; b < 128; b++) if ((s->r[b >> 6] | s->w[b >> 6]) >> (b & 63) & 1) { if (lo < 0) lo = b; hi = b; }
          P("%s{\"thread\":%d,\"reads\":%llu,\"writes\":%llu,\"from\":%d,\"to\":%d,\"bytes\":%d,\"rows\":[", x > i ? "," : "", ts[s->phase & 255]->id, LL(s->reads), LL(s->writes), lo, hi, mt_ones((u64[2]){s->r[0] | s->w[0], s->r[1] | s->w[1]}));
          for (int r = 0; r < 4 && s->row[r] >= 0; r++) P("%s%d", r ? "," : "", s->row[r]);
          P("]}");
        }
        P("]}"); first = 0;
      }
    }
    i = j;
  }
  P("],\"shared\":{\"written_by_two\":%zu,\"other_bytes\":%zu,\"same_bytes\":%zu,\"one_writer\":%zu},", written, falsely, truly, readers);
}

static void mt_print(const char *path) {
  FILE *f = fopen(path, "wb");
  if (!f) { fprintf(stderr, "memory map: cannot write the result\n"); exit(66); }
  const Thread *ts[256]; int nt = 0;
  for (Thread *t = mt_threads; t && nt < 256; t = t->next) if (t->accesses || t->main) ts[nt++] = t;     /* the first thread even with none: its loops' turns are counted too */
  for (int i = 0; i < nt; i++) for (int j = i + 1; j < nt; j++) if (ts[j]->id < ts[i]->id) { const Thread *x = ts[i]; ts[i] = ts[j]; ts[j] = x; }
  P("{\"cut\":%s,\"buffers\":[", mt_cut ? "true" : "false");
  for (int i = 0; i < mt_np; i++) P("%s[%llu,%llu]", i ? "," : "", LL(mt_lo[i]), LL(mt_hi[i]));
  /* a digest (FNV-1a) of what the kernel wrote: the same as without the recording, or something is wrong with it */
  P("],\"digest\":[");
  for (int i = 0; i < mt_np; i++) { u64 d = 0xcbf29ce484222325ull; for (u64 a = mt_lo[i]; a < mt_hi[i]; a++) d = (d ^ *(const unsigned char *)a) * 0x100000001b3ull; P("%s%llu", i ? "," : "", LL(d)); }
  P("],\"lines\":[");
  /* distinct lines, pages and bytes by region, over all threads */
  size_t n = 0;
  for (int i = 0; i < nt; i++) n += ts[i]->nlines;
  size_t k = 0;
  typedef struct { u64 line, m[2]; } Used;
  Used *used = (Used *)mt_new(sizeof(Used) * (n + 1));
  for (int i = 0; i < nt; i++) for (uint32_t j = 0; j < ts[i]->nlines; j++) { Line *l = &ts[i]->lines[j]; if (l->reads + l->writes) used[k++] = (Used){l->line, {l->r[0] | l->w[0], l->r[1] | l->w[1]}}; }
  n = k;
  qsort(used, n, sizeof *used, mt_u64);
  size_t lines[MOST + 1] = {0}, pages[MOST + 1] = {0}; u64 bytes[MOST + 1] = {0}, last_page[MOST + 1]; memset(last_page, 255, sizeof last_page);
  for (size_t i = 0; i < n;) {
    u64 m[2] = {0, 0}, line = used[i].line;
    for (; i < n && used[i].line == line; i++) { m[0] |= used[i].m[0]; m[1] |= used[i].m[1]; }
    int r = mt_region_of(line << mt_line_bits);
    lines[r]++; bytes[r] += mt_ones(m);
    u64 page = line << mt_line_bits >> PAGE_BITS;
    if (page != last_page[r]) { pages[r]++; last_page[r] = page; }
  }
  for (int r = 0; r <= MOST; r++) if (r < mt_np || r == MOST) P("%s{\"lines\":%zu,\"pages\":%zu,\"bytes\":%llu}", r ? "," : "", lines[r], pages[r], LL(bytes[r]));
  P("],");
  mt_sharing(f, ts, nt);
  P("\"threads\":[");
  for (int i = 0; i < nt; i++) {
    const Thread *t = ts[i];
    uint32_t lines_ = 0;
    for (uint32_t j = 0; j < t->nlines; j++) lines_ += t->lines[j].reads + t->lines[j].writes > 0;
    P("%s{\"id\":%d,\"accesses\":%llu,\"touches\":%llu,\"lines\":%u,\"cold\":%llu,\"width\":%llu,\"hist\":[", i ? "," : "", t->id, LL(t->accesses), LL(t->touches), lines_, LL(t->cold), LL(t->width));
    for (int b = 0; b < 40; b++) P("%s%llu", b ? "," : "", LL(t->hist[b]));
    P("],\"grid\":[");
    int first = 1;
    for (int r = 0; r <= MOST; r++) for (int y = 0; y < AB; y++) for (int x = 0; x < TB; x++) {
      const Cell *c = &t->grid[r][y][x];
      if (c->reads | c->writes) { P("%s[%d,%d,%d,%u,%u,%u,%u,%u]", first ? "" : ",", r, y, x, c->reads, c->writes, c->l1, c->l2, c->first); first = 0; }
    }
    P("],\"seen\":[");
    for (uint32_t j = 0; j < t->nseen; j++) P("%s[%llu,%d,%llu,%lld]", j ? "," : "", LL(t->seen[j].at), mt_sites[t->seen[j].site].row, LL(t->seen[j].addr), (long long)t->seen[j].far);
    P("],\"sites\":[");
    first = 1;
    for (int s = 0; s < mt_nsites; s++) {
      const Stat *x = &t->stat[s];
      if (!x->count) continue;
      Dl_info info; const char *name = "";
      if (mt_sites[s].kind && x->region[R_STATIC] && dladdr((void *)x->first, &info) && info.dli_sname) name = info.dli_sname;
      P("%s{\"site\":%d,\"count\":%llu,\"reads\":%llu,\"writes\":%llu,\"bytes\":%llu,\"first\":%llu,\"lo\":%llu,\"hi\":%llu,\"split\":%llu,\"other\":%llu,\"name\":\"%s\",\"level\":[%llu,%llu,%llu,%llu],\"region\":{", first ? "" : ",", s, LL(x->count),
        LL(x->reads), LL(x->writes), LL(x->bytes), LL(x->first), LL(x->lo), LL(x->hi), LL(x->split), LL(x->other), name, LL(x->level[0]), LL(x->level[1]), LL(x->level[2]), LL(x->level[3]));
      int g = 1;
      for (int r = 0; r < REGIONS; r++) if (x->region[r]) { P("%s\"%d\":%llu", g ? "" : ",", r, LL(x->region[r])); g = 0; }
      P("},\"strides\":[");
      for (int j = 0; j < x->ns; j++) P("%s[%lld,%llu]", j ? "," : "", (long long)x->s[j].by, LL(x->s[j].times));
      P("]}"); first = 0;
    }
    P("]}");
  }
  P("]}");
  if (fclose(f)) { fprintf(stderr, "memory map: cannot write the result\n"); exit(66); }
}

/* memory N FROM COUNT WARM LINE_BITS L1_LINES L2_LINES SECONDS OUT COUNT... SCALAR... */
static int mt_run(const Param *ps, int np, int ns, void (*call)(size_t), int argc, char **argv) {
  if (argc != 10 + np + ns) { fprintf(stderr, "memory map: bad arguments\n"); return 64; }
  const size_t n = strtoull(argv[1], 0, 10);
  mt_from = strtoull(argv[2], 0, 10); mt_count = strtoull(argv[3], 0, 10);
  const int warm = atoi(argv[4]);
  mt_line_bits = strtoull(argv[5], 0, 10); mt_l1 = strtoull(argv[6], 0, 10); mt_l2 = strtoull(argv[7], 0, 10);
  if (np) mt_np = np;                                    /* or anyfn.py laid the buffers out */
  mt_first = pthread_self();
  for (int i = 0; i < ns; i++) scalar_[i] = strtod(argv[10 + np + i], 0);
  for (int i = 0; i < np; i++) {                         /* laid out as harness.h lays them out for a timed run */
    count_[i] = strtoull(argv[10 + i], 0, 10);
    const size_t bytes = count_[i] * ps[i].size;
    char *raw = 0;
    if (posix_memalign((void **)&raw, 16384, bytes + 16384)) { fprintf(stderr, "harness: out of memory\n"); return 65; }
    buf[i] = raw + 256 * i;
    fill(buf[i], ps[i].type, count_[i], (uint32_t)i + 1);
    if (ps[i].out && warm) { pristine[i] = malloc(bytes + 1); memcpy(pristine[i], buf[i], bytes); }
    mt_lo[i] = (u64)buf[i]; mt_hi[i] = mt_lo[i] + bytes; mt_past[i] = (u64)raw + bytes + 16384;
  }
  Dl_info me; dladdr((void *)mt_hit, &me);
  const struct mach_header_64 *mh = (const struct mach_header_64 *)me.dli_fbase;
  mt_image_lo = (u64)mh; mt_image_hi = 0;
  const struct load_command *c = (const struct load_command *)(mh + 1); u64 text = 0;
  for (uint32_t i = 0; i < mh->ncmds; i++, c = (const struct load_command *)((const char *)c + c->cmdsize)) if (c->cmd == LC_SEGMENT_64) {
    const struct segment_command_64 *s = (const struct segment_command_64 *)c;
    if (!strcmp(s->segname, "__TEXT")) text = s->vmaddr;
    if (s->vmaddr + s->vmsize > mt_image_hi) mt_image_hi = s->vmaddr + s->vmsize;
  }
  mt_image_hi = mt_image_hi - text + mt_image_lo;
  mt_deadline = clock_gettime_nsec_np(CLOCK_UPTIME_RAW) + strtoull(argv[8], 0, 10) * 1000000000ull;
  if (MT_PATH) mt_path = mt_new(4 * (size_t)MT_PATH + 4);
  atomic_store(&mt_phase, 1);
  atomic_store(&mt_on, 1);
  mt_filling = warm;
  if (warm) {                                            /* one call to fill the caches, then start counting but remember what was touched when */
    call(n);
    atomic_store(&mt_on, 0);
    if (restore_) restore_();
    for (int i = 0; i < np; i++) if (ps[i].out) memcpy(buf[i], pristine[i], count_[i] * ps[i].size);
    for (Thread *t = mt_threads; t; t = t->next) {
      memset(t->stat, 0, sizeof(Stat) * mt_nsites); memset(t->hist, 0, sizeof t->hist); memset(t->grid, 0, sizeof(Cell) * AB * TB * (MOST + 1));
      for (uint32_t i = 0; i < t->nlines; i++) { Line *l = &t->lines[i]; l->r[0] = l->r[1] = l->w[0] = l->w[1] = l->reads = l->writes = 0; }
      t->accesses = t->touches = t->cold = 0; t->width = 1; t->nseen = 0; t->nshared = 0; memset(t->sslot, 0, 4 * ((size_t)t->smask + 1));
    }
    atomic_store(&mt_on, 1);
  }
  mt_filling = 0;
  call(n);
  atomic_store(&mt_on, 0);
  mt_print(argv[9]);
  if (MT_PATH) {
    FILE *f = fopen("path.bin", "wb");
    if (!f) { fprintf(stderr, "memory map: can't write the branches\n"); return 65; }
    fwrite(mt_path, 4, mt_npath, f);
    fclose(f);
  }
  if (MT_RAW) {
    FILE *f = fopen("raw.bin", "wb");
    if (!f) { fprintf(stderr, "memory map: can't write the accesses\n"); return 65; }
    for (Thread *t = mt_threads; t; t = t->next) fwrite(t->raw, sizeof(Raw), t->nraw, f);
    fclose(f);
  }
  return 0;
}
