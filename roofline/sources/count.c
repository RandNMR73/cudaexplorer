/* count.c: what one call of a kernel does, for the roofline. Linked with the compiler's own assembly, into which cpu.py put calls. config.h, written by
   cpu.py, says how many blocks, regions and accesses there are and how the caches are shaped. The first call only fills the caches; the second is counted.

   Built two ways. COUNTING: every block's counter and every load and store, whose lines go through caches of the chip's sizes (the rules are those of
   cache/model.py: whole lines, a store that misses brings its line, a changed line goes back when it is dropped, the line unused longest goes first; built with DRAWN, one drawn at random).
   Without it only the clock is read, where control passes from one loop to another. */
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#include "config.h"
typedef uint64_t u64;
#define LOG 4096                                /* passages from one region to another kept one by one */

u64 rl_count[NBLOCKS + 1];
u64 rl_state[4];                                /* the timed build's: when it last changed, the region, how many changes, and whether it is on */
u64 rl_ticks[NREGIONS], rl_entries[NREGIONS], rl_log[LOG];
uint8_t rl_which[LOG];
static u64 calls_, steps_, uneven_;

#if COUNTING
typedef struct { u64 loads, stores, read, written; u64 in[NLEVELS + 1], fill[NLEVELS + 1], out[NLEVELS + 1]; } Sum;   /* in: brought by loads, fill: by stores, out: written back; lines, at the way into each level */
typedef struct { u64 tag; int prev, next, chain; uint8_t valid, dirty; } Line;
typedef struct { int sets, ways, *head, *tail, *hash; unsigned mask; Line *line; int used; } Cache;   /* sets == 1: any line anywhere, found by hash */
static Cache caches[NLEVELS];
static Sum sum_[NREGIONS], now_;
static u64 last_[NBLOCKS + 1], per_[NREGIONS][NBLOCKS + 1], deadline_;
static int region_, on_, steps_kept_;
static struct Step { int region; Sum sum; u64 *count; } step_[LOG];
extern const Site rl_sites[];

static void setup(void) {
  static const int shape[][2] = SHAPES;
  for (int l = 0; l < NLEVELS; l++) {
    Cache *c = &caches[l];
    c->sets = shape[l][0]; c->ways = shape[l][1];
    long n = (long)c->sets * c->ways;
    c->line = (Line *)calloc((size_t)n, sizeof(Line));
    c->head = (int *)malloc(sizeof(int) * (size_t)c->sets); c->tail = (int *)malloc(sizeof(int) * (size_t)c->sets);
    for (int s = 0; s < c->sets; s++) {         /* a list of its places, the one used last first */
      c->head[s] = s * c->ways; c->tail[s] = (s + 1) * c->ways - 1;
      for (int w = 0; w < c->ways; w++) { Line *x = &c->line[s * c->ways + w]; x->prev = w ? s * c->ways + w - 1 : -1; x->next = w < c->ways - 1 ? s * c->ways + w + 1 : -1; }
    }
    unsigned size = 64;
    while (size < 2 * (unsigned)n) size *= 2;
    c->mask = size - 1;
    c->hash = c->sets == 1 ? (int *)malloc(sizeof(int) * size) : 0;
    if (c->hash) memset(c->hash, 255, sizeof(int) * size);
  }
}
static unsigned key(const Cache *c, u64 tag) { return (unsigned)((tag * 0x9E3779B97F4A7C15ull) >> 32) & c->mask; }
static int find(const Cache *c, u64 tag) {
  if (c->hash) { for (int i = c->hash[key(c, tag)]; i >= 0; i = c->line[i].chain) if (c->line[i].tag == tag) return i; return -1; }
  int s = (int)(tag % (u64)c->sets) * c->ways;
  for (int i = s; i < s + c->ways; i++) if (c->line[i].valid && c->line[i].tag == tag) return i;
  return -1;
}
static void first(Cache *c, int i) {
  int s = i / c->ways;
  Line *x = &c->line[i];
  if (c->head[s] == i) return;
  c->line[x->prev].next = x->next;
  if (x->next >= 0) c->line[x->next].prev = x->prev; else c->tail[s] = x->prev;
  x->prev = -1; x->next = c->head[s]; c->line[c->head[s]].prev = i; c->head[s] = i;
}
static void put(int l, u64 tag);
static int place(int l, u64 tag, int dirty) {
  Cache *c = &caches[l];
  int s = (int)(tag % (u64)c->sets), i = c->tail[s];
#if DRAWN
  static u64 seed = 88172645463325252ull;       /* which line really goes isn't known: this build draws one, to see how much that matters */
  if (c->line[i].valid) { seed ^= seed << 13; seed ^= seed >> 7; seed ^= seed << 17; i = s * c->ways + (int)(seed % (u64)c->ways); }
#endif
  Line *x = &c->line[i];
  if (x->valid) {
    if (x->dirty) { now_.out[l + 1]++; if (l + 1 < NLEVELS) put(l + 1, x->tag); }
    if (c->hash) { int *at = &c->hash[key(c, x->tag)]; while (*at != i) at = &c->line[*at].chain; *at = x->chain; }
  }
  x->tag = tag; x->valid = 1; x->dirty = (uint8_t)dirty;
  if (c->hash) { int *at = &c->hash[key(c, tag)]; x->chain = *at; *at = i; }
  first(c, i);
  return i;
}
static void put(int l, u64 tag) { int i = find(&caches[l], tag); if (i < 0) place(l, tag, 1); else { caches[l].line[i].dirty = 1; first(&caches[l], i); } }
static void ask(int l, u64 tag, int store, int top) {
  if (l >= NLEVELS) return;
  int i = find(&caches[l], tag);
  if (i < 0) {
    if (store) now_.fill[l + 1]++; else now_.in[l + 1]++;
    ask(l + 1, tag, store, 0);
    i = find(&caches[l], tag);
    if (i < 0) i = place(l, tag, 0);
  } else first(&caches[l], i);
  if (top && store) caches[l].line[i].dirty = 1;
}
static void touch(u64 addr, u64 size, int kind) {
  if (!size) return;
  for (u64 t = addr / LINE; t <= (addr + size - 1) / LINE; t++) { if (kind & 1) ask(0, t, 0, 1); if (kind & 2) ask(0, t, 1, 1); }
  if (kind & 1) now_.read += size;
  if (kind & 2) now_.written += size;
}
static void add(Sum *a, const Sum *b) { for (size_t i = 0; i < sizeof(Sum) / sizeof(u64); i++) ((u64 *)a)[i] += ((const u64 *)b)[i]; }
static void pass(int to) {                      /* what was done since the last passage belongs to the region it is leaving */
  add(&sum_[region_], &now_);
  u64 *keep = steps_ < LOG && (steps_ + 1) * NBLOCKS < 4000000 ? (u64 *)malloc(sizeof(u64) * (NBLOCKS + 1)) : 0;
  for (int b = 0; b < NBLOCKS; b++) { u64 d = rl_count[b] - last_[b]; last_[b] = rl_count[b]; per_[region_][b] += d; if (keep) keep[b] = d; }
  if (keep) { step_[steps_] = (struct Step){region_, now_, keep}; steps_kept_ = (int)steps_ + 1; }
  steps_++;
  memset(&now_, 0, sizeof now_);
  rl_entries[to]++; region_ = to;
}
void rl_hit(u64 addr, u64 site, const u64 *x) {
  const Site *s = &rl_sites[site];
  static unsigned often;
  if (!(++often & 0xfffff) && clock_gettime_nsec_np(CLOCK_UPTIME_RAW) > deadline_) { fprintf(stderr, "roofline: too long\n"); exit(70); }
  if (s->kind == 9) { if (on_) pass(s->size); return; }
  if (s->kind <= 3) { touch(addr, (u64)s->size, s->kind); if (s->kind & 1) now_.loads++; if (s->kind & 2) now_.stores++; return; }
  const u64 n = s->kind == 6 ? x[1] : x[2];     /* memcpy, memset and bzero: the lines, in order */
  for (u64 done = 0, step; done < n; done += step) {
    step = LINE - (x[0] + done) % LINE;
    if (step > n - done) step = n - done;
    if (s->kind == 4) touch(x[1] + done, step, 1);
    touch(x[0] + done, step, 2);
  }
}
/* x16: address, w17: site. Saves everything a call may change, flags included; as in cpu/memtrace.h */
__asm__(".text\n.p2align 2\n.globl _rl_enter\n_rl_enter:\n"
        "sub sp, sp, #704\n"
        "stp x0, x1, [sp]\nstp x2, x3, [sp, #16]\nstp x4, x5, [sp, #32]\nstp x6, x7, [sp, #48]\nstp x8, x9, [sp, #64]\nstp x10, x11, [sp, #80]\n"
        "stp x12, x13, [sp, #96]\nstp x14, x15, [sp, #112]\nstp x29, x30, [sp, #128]\nmrs x0, nzcv\nstr x0, [sp, #144]\n"
        "stp q0, q1, [sp, #160]\nstp q2, q3, [sp, #192]\nstp q4, q5, [sp, #224]\nstp q6, q7, [sp, #256]\nstp q16, q17, [sp, #416]\nstp q18, q19, [sp, #448]\n"
        "stp q20, q21, [sp, #480]\nstp q22, q23, [sp, #512]\nstp q24, q25, [sp, #544]\nstp q26, q27, [sp, #576]\nstp q28, q29, [sp, #608]\nstp q30, q31, [sp, #640]\n"
        "stp q8, q9, [sp, #288]\nstp q10, q11, [sp, #320]\nstp q12, q13, [sp, #352]\nstp q14, q15, [sp, #384]\n"
        "add x29, sp, #128\nmov x0, x16\nmov w1, w17\nmov x2, sp\nbl _rl_hit\n"
        "ldp q0, q1, [sp, #160]\nldp q2, q3, [sp, #192]\nldp q4, q5, [sp, #224]\nldp q6, q7, [sp, #256]\nldp q16, q17, [sp, #416]\nldp q18, q19, [sp, #448]\n"
        "ldp q20, q21, [sp, #480]\nldp q22, q23, [sp, #512]\nldp q24, q25, [sp, #544]\nldp q26, q27, [sp, #576]\nldp q28, q29, [sp, #608]\nldp q30, q31, [sp, #640]\n"
        "ldp q8, q9, [sp, #288]\nldp q10, q11, [sp, #320]\nldp q12, q13, [sp, #352]\nldp q14, q15, [sp, #384]\n"
        "ldr x0, [sp, #144]\nmsr nzcv, x0\nldp x0, x1, [sp]\nldp x2, x3, [sp, #16]\nldp x4, x5, [sp, #32]\nldp x6, x7, [sp, #48]\nldp x8, x9, [sp, #64]\n"
        "ldp x10, x11, [sp, #80]\nldp x12, x13, [sp, #96]\nldp x14, x15, [sp, #112]\nldp x29, x30, [sp, #128]\nadd sp, sp, #704\nret\n");

static void show(FILE *f, const Sum *s, const u64 *count) {
  fprintf(f, "{\"loads\":%llu,\"stores\":%llu,\"read\":%llu,\"written\":%llu,\"levels\":[", s->loads, s->stores, s->read, s->written);
  for (int l = 1; l <= NLEVELS; l++) fprintf(f, "%s[%llu,%llu,%llu]", l > 1 ? "," : "", s->in[l] * LINE, s->out[l] * LINE, s->fill[l] * LINE);
  fprintf(f, "],\"blocks\":{");
  for (int b = 0, some = 0; b < NBLOCKS; b++) if (count[b]) fprintf(f, "%s\"%d\":%llu", some++ ? "," : "", b, count[b]);
  fprintf(f, "}}");
}
void rl_call(void (*call)(size_t), size_t n) {
  setup();
  deadline_ = clock_gettime_nsec_np(CLOCK_UPTIME_RAW) + SECONDS * 1000000000ull;
  call(n);
  memset(&now_, 0, sizeof now_); memcpy(last_, rl_count, sizeof last_); memset(rl_entries, 0, sizeof rl_entries);
  on_ = 1; region_ = 0;
  call(n);
  pass(0);
  FILE *f = fopen("roof.json", "w");
  if (!f) exit(66);
  fprintf(f, "{\"steps\":%llu,\"regions\":[", steps_);
  for (int r = 0; r < NREGIONS; r++) { fprintf(f, "%s{\"entries\":%llu,\"did\":", r ? "," : "", rl_entries[r]); show(f, &sum_[r], per_[r]); fprintf(f, "}"); }
  fprintf(f, "],\"log\":[");
  for (int i = 0; (u64)steps_kept_ == steps_ && i < steps_kept_; i++) { fprintf(f, "%s{\"region\":%d,\"did\":", i ? "," : "", step_[i].region); show(f, &step_[i].sum, step_[i].count); fprintf(f, "}"); }
  fprintf(f, "]}\n");
  fclose(f);
}
#else
static u64 clock_(void) { u64 t; __asm__ volatile("mrs %0, cntvct_el0" : "=r"(t)); return t; }
static void save(void) {
  FILE *f = fopen("roof.json", "w");
  if (!f) return;
  fprintf(f, "{\"calls\":%llu,\"steps\":%llu,\"uneven\":%llu,\"regions\":[", calls_, steps_, uneven_);
  for (int r = 0; r < NREGIONS; r++) fprintf(f, "%s[%llu,%llu]", r ? "," : "", rl_ticks[r], rl_entries[r]);
  fprintf(f, "],\"log\":[");
  for (u64 i = 0; steps_ <= LOG && i < steps_; i++) fprintf(f, "%s[%d,%llu]", i ? "," : "", rl_which[i], rl_log[i]);
  fprintf(f, "]}\n");
  fclose(f);
}
/* Asm put into the kernel does the passing: it adds the time since the last change to the region it leaves. This opens and closes a call. */
void rl_call(void (*call)(size_t), size_t n) {
  if (!calls_) atexit(save);
  rl_state[1] = 0; rl_state[2] = 0;
  rl_state[0] = clock_();
  call(n);
  u64 t = clock_() - rl_state[0], i = rl_state[2];
  rl_ticks[rl_state[1]] += t;
  if (i < LOG) { rl_log[i] += t; rl_which[i] = (uint8_t)rl_state[1]; }
  if (calls_++ && steps_ != i + 1) uneven_++;
  steps_ = i + 1;
}
#endif
