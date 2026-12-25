/* replay.c: gives every recorded access the name of its data and plays it through simulated caches, by the rules of cache/model.py (tests hold the two against
   each other): each thread's first cache, one second cache for all, two TLBs, the line unused longest goes first, a write takes the line from the other threads.

     replay FOLDER < plan       FOLDER is what watch.c wrote. The plan, a line each:
       C sets ways l2_lines tlb1 tlb2    the caches, in lines of 128 bytes and pages of 16 KB
       G group stride header fields      an array of `stride` bytes an element, after `header` bytes; B group field count …   the field of each byte, in runs
       S stack group                     blocks asked for by that chain of calls belong to that group
       V address size group              a global
       F first last sp|fp offset size group    a variable in a function's frame
       N group align pointer parts size…; Q group part offset count …    lay the group out another way: each byte's part and place in it, in runs.
                                         pointer: where in part 0 a pointer to the other parts is kept, -1 when they are arrays beside it
       L unit                            only: do the turns of the marked loop depend on each other? loop.h. unit: bytes looked at together, 1 or 4
       T group row element [pc...]       the group's arrays walked the other way round: rows of `row` bytes become columns. With pcs, only for those instructions, as when
                                         their two loops are swapped
     Without G: for each stack, the places in the code that use its blocks, and a few offsets of each.

   Misses are "followed" when the same instruction missed the lines before it at the same step of 1, 2, 4 … 64 lines, which is what an M3 fetches ahead of time. */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <fcntl.h>
#include <sys/mman.h>
#include <sys/stat.h>
#include "trace.h"
typedef unsigned __int128 Bits;
#define MAXG 1024
#define THREADS 64
#define MANY 0xffffffffu
static void *grab(u64 n) { void *p = calloc(1, n ? n : 1); if (!p) { fprintf(stderr, "out of memory\n"); exit(3); } return p; }
static void *grow(void *p, u64 n) { p = realloc(p, n); if (!p) { fprintf(stderr, "out of memory\n"); exit(3); } return p; }
static u64 mix(u64 x) { x *= 0x9e3779b97f4a7c15ull; return x ^ x >> 31; }

/* ---- number to number, growing */
typedef struct { u64 *k; u32 *v; u64 mask, n; } Map;
static void map_new(Map *m, u64 size) { m->k = grab(size * 8); m->v = grab(size * 4); m->mask = size - 1; m->n = 0; }
static u32 *map_at(Map *m, u64 key) {           /* 0 when it is new; the key 0 isn't used */
  if (!m->k) map_new(m, 1024);
  if (m->n * 2 > m->mask) { Map b; map_new(&b, (m->mask + 1) * 4); for (u64 i = 0; i <= m->mask; i++) if (m->k[i]) *map_at(&b, m->k[i]) = m->v[i]; free(m->k); free(m->v); *m = b; }
  u64 h = mix(key) & m->mask;
  while (m->k[h] && m->k[h] != key) h = (h + 1) & m->mask;
  if (!m->k[h]) { m->k[h] = key; m->n++; }
  return &m->v[h];
}

static u32 map_see(Map *m, u64 key) {           /* what is there, or 0 */
  if (!m->k) return 0;
  u64 h = mix(key) & m->mask;
  while (m->k[h] && m->k[h] != key) h = (h + 1) & m->mask;
  return m->k[h] ? m->v[h] : 0;
}

/* ---- a cache that can put any line anywhere */
typedef struct { u32 cap, n, first, last, *head, mask, *next, *prev, *chain; u64 *key; } Lru;
static void lru_new(Lru *c, u32 cap) {
  u32 size = 1; while (size < cap * 2) size *= 2;
  c->cap = cap; c->mask = size - 1; c->n = 0; c->first = c->last = MANY;
  c->head = grab(size * 4ull); memset(c->head, 255, size * 4ull);
  c->next = grab(cap * 4ull); c->prev = grab(cap * 4ull); c->chain = grab(cap * 4ull); c->key = grab(cap * 8ull);
}
static void unlink_(Lru *c, u32 i) { if (c->prev[i] != MANY) c->next[c->prev[i]] = c->next[i]; else c->first = c->next[i]; if (c->next[i] != MANY) c->prev[c->next[i]] = c->prev[i]; else c->last = c->prev[i]; }
static void front(Lru *c, u32 i) { c->prev[i] = MANY; c->next[i] = c->first; if (c->first != MANY) c->prev[c->first] = i; c->first = i; if (c->last == MANY) c->last = i; }
static int lru(Lru *c, u64 key) {               /* 1 when it was there; it is afterwards */
  u32 h = mix(key) & c->mask, i = c->head[h];
  while (i != MANY && c->key[i] != key) i = c->chain[i];
  if (i != MANY) { if (c->first != i) { unlink_(c, i); front(c, i); } return 1; }
  if (c->n < c->cap) i = c->n++;
  else {
    i = c->last; unlink_(c, i);
    u32 *p = &c->head[mix(c->key[i]) & c->mask]; while (*p != i) p = &c->chain[*p]; *p = c->chain[i];
  }
  c->key[i] = key; c->chain[i] = c->head[h]; c->head[h] = i; front(c, i);
  return 0;
}

#include "loop.h"

/* ---- the plan */
typedef struct { int group, stride, header, fields; u8 *of; int parts, pointer, align, *psize; u8 *part; u32 *at; u64 row, elem; u64 far; u32 *only; int nonly; } Group;
static Group g[MAXG];
static int groups = 1, naming, sets = 128, ways = 8, l2lines = 131072, t1 = 160, t2 = 3136;
static int stack_group[65536];
typedef struct { u64 lo, size; int group; } Var;
typedef struct { u32 lo, hi; int fp; long at; u64 size; int group; } Local;
static Var *vars; static int nvars; static Local *locals; static int nlocals;
static int by_lo(const void *a, const void *b) { u64 x = ((Var *)a)->lo, y = ((Var *)b)->lo; return x < y ? -1 : x > y; }

/* ---- blocks */
typedef struct { u64 addr, size, count, born_at; u32 group, stack, born, func; u32 fp; u16 thread; u8 kind, live; u8 *rd, *wr; u64 *fresh; } Block;
static Block *b; static u32 nb = 1, bcap;
typedef struct { u32 whole, *part; } Page;
static Map page_of; static Page *pages; static u32 npages = 1, pcap;
static Page *page(u64 a, int make) {
  u32 *v = map_at(&page_of, (a >> 14) + 1);
  if (!*v) { if (!make) return 0; if (npages >= pcap) pages = grow(pages, (pcap = pcap ? pcap * 2 : 4096) * sizeof(Page)); pages[npages] = (Page){0, 0}; *v = npages++; }
  return &pages[*v];
}
static void cover(u64 lo, u64 hi, u32 id) {
  lo &= ~15ull; hi = (hi + 15) & ~15ull;
  while (lo < hi) {
    Page *p = page(lo, 1);
    u64 end = (lo | 16383) + 1;
    if (!(lo & 16383) && end <= hi) { free(p->part); p->part = 0; p->whole = id; lo = end; continue; }
    if (!p->part) { p->part = grab(1024 * 4); if (p->whole) for (int i = 0; i < 1024; i++) p->part[i] = p->whole; }
    for (; lo < hi && lo < end; lo += 16) p->part[lo >> 4 & 1023] = id;
  }
}
static u32 block_at(u64 a) {
  static u64 last = ~0ull; static u32 lastv;
  if (a >> 14 != last) { u32 *v = map_at(&page_of, (a >> 14) + 1); if (!*v) return 0; last = a >> 14; lastv = *v; }
  Page *p = &pages[lastv];
  return p->part ? p->part[a >> 4 & 1023] : p->whole;
}

/* ---- what is counted */
typedef struct { u64 n, writes, bytes, l1, l2, follow1, follow2, tlb, walk, unsure, taken, apart, atomics; } Tally;
static Tally *tally; static u64 *tally_key; static u32 ntally = 1, tcap; static Map tally_of;
static Tally *count(u64 key) {
  u32 *v = map_at(&tally_of, key + 1);
  if (!*v) { if (ntally >= tcap) { tcap = tcap ? tcap * 2 : 4096; tally = grow(tally, tcap * sizeof(Tally)); tally_key = grow(tally_key, tcap * 8); } memset(&tally[ntally], 0, sizeof(Tally)); tally_key[ntally] = key; *v = ntally++; }
  return &tally[*v];
}
typedef struct { u64 fetched, used, blocks, bytes, live, peak, livebytes, peakbytes, biggest, unread, untouched, life, shortlived, dead, writes_only; u32 first, last; } Sum;
static Sum sum[MAXG];
typedef struct { u64 key, mask, last; int group; } Visit;
static Visit *visits; static Map visit_of; static u64 *vmask, *vcount; static int *vgroup; static u32 nvisit = 1, vcap;
static void visited(int group, u64 mask) {
  u64 key = mix(mask ^ (u64)group << 56) | 1;
  u32 *v = map_at(&visit_of, key);
  if (!*v) { if (nvisit >= vcap) { vcap = vcap ? vcap * 2 : 1024; vmask = grow(vmask, vcap * 8); vcount = grow(vcount, vcap * 8); vgroup = grow(vgroup, vcap * 4); } vmask[nvisit] = mask; vcount[nvisit] = 0; vgroup[nvisit] = group; *v = nvisit++; }
  vcount[*v]++;
}
/* What a core would fetch ahead: misses that go on by the same step, a power of two up to 64 lines (measured on an M3, docs/CACHES.md). They are followed for each instruction, and for the
   core as a whole, since with elements of 56 bytes each new line is reached first by another store. How many streams a core follows wasn't measured: 16 is an assumption */
#define STREAMS 4
#define CORE 16
typedef struct { long step[CORE]; u64 last[CORE]; int oldest; } Streams;
static Streams core[THREADS];
static int stream(Streams *s, u64 line, int most) {
  int j = 0;
  while (j < most && !(s->last[j] && line != s->last[j] && line + 64 >= s->last[j] && line <= s->last[j] + 64)) j++;
  if (j == most) { j = s->oldest; s->oldest = (j + 1) % most; s->step[j] = 0; s->last[j] = line; return 0; }
  long step = (long)(line - s->last[j]); u64 far = step < 0 ? -step : step;
  int follow = step == s->step[j] && !(far & (far - 1));
  s->step[j] = step; s->last[j] = line;
  return follow;
}
/* one instruction of one thread in one group: how it steps. */
typedef struct { u64 key, last, n; long step[8]; u64 times[8]; Streams to; u64 turned; long turn_step; } Walk;
static Walk *walk; static u32 nwalk = 1, wcap; static Map walk_of;
/* two sides of a line */
typedef struct { u64 key, n; u64 mine, theirs; } Pair;
static Pair *pairs; static u32 npairs = 1, paircap; static Map pair_of;
typedef struct { Bits bytes; u64 elem; u16 field, group; u8 by, on; } Lost;
static Lost *lost; static u32 nlost = 1, lostcap; static Map lost_of;
static Map holders; static u64 *held; static u32 nheld = 1, heldcap;
static u64 lines_fought; static Map fought;

/* ---- the first caches */
typedef struct { u64 line; Bits used; u16 group, changed; } Way;       /* changed: it goes back to the second cache when it is dropped */
static Way *l1[THREADS]; static Lru l2, tlb[THREADS], tlb2[THREADS]; static int threads_seen;
static Map ever; static int gaps;
static void out_of(Way *w) { if (w->line) { Sum *s = &sum[w->group]; s->fetched += 128; s->used += __builtin_popcountll((u64)w->used) + __builtin_popcountll((u64)(w->used >> 64)); } }
static u64 *holder(u64 line) { u32 *v = map_at(&holders, line + 1); if (!*v) { if (nheld >= heldcap) held = grow(held, (heldcap = heldcap ? heldcap * 2 : 65536) * 8); held[nheld] = 0; *v = nheld++; } return &held[*v]; }

static void touch(int t, u64 a, int n, int w, Tally *y, Walk *k, int group, int field, u64 elem) {
  u64 line = a >> 7;
  Bits bytes = (n == 128 ? ~(Bits)0 : ((Bits)1 << n) - 1) << (a & 127);
  if (threads_seen > 1) {
    if (w) {
      u64 *h = holder(line), others = *h & ~(1ull << t);
      while (others) {
        int o = __builtin_ctzll(others); others &= others - 1;
        Way *s = &l1[o][line % sets * ways];
        for (int i = 0; i < ways; i++) if (s[i].line == line) { out_of(&s[i]); if (s[i].changed) lru(&l2, line); memmove(s + i, s + i + 1, (ways - 1 - i) * sizeof *s); s[ways - 1] = (Way){0, 0, 0, 0}; break; }
        u32 *v = map_at(&lost_of, (line + 1) << 6 | o);
        if (!*v) { if (nlost >= lostcap) lost = grow(lost, (lostcap = lostcap ? lostcap * 2 : 4096) * sizeof(Lost)); *v = nlost++; }
        lost[*v] = (Lost){0, elem, (u16)field, (u16)group, (u8)t, 1};
      }
      *h &= 1ull << t;
      if (nlost > 1) for (int o = 0; o < threads_seen; o++) if (o != t) { u32 v = map_see(&lost_of, (line + 1) << 6 | o); if (v && lost[v].on) lost[v].bytes |= bytes; }
    }
  }
  Way *s = &l1[t][line % sets * ways];
  int i = 0;
  while (i < ways && s[i].line != line) i++;
  if (i < ways) { Way x = s[i]; x.used |= bytes; x.changed |= w; memmove(s + 1, s, i * sizeof *s); s[0] = x; return; }
  y->l1++;
  if (threads_seen > 1 && !w) for (u64 others = *holder(line) & ~(1ull << t); others; others &= others - 1) {         /* a read has another core's changed copy written back first */
    Way *q = &l1[__builtin_ctzll(others)][line % sets * ways];
    for (int j = 0; j < ways; j++) if (q[j].line == line && q[j].changed) { q[j].changed = 0; lru(&l2, line); }
  }
  int follow = stream(&core[t], line, CORE);
  if (k) follow |= stream(&k->to, line, STREAMS);
  y->follow1 += follow;
  if (threads_seen > 1) {
    u32 v = map_see(&lost_of, (line + 1) << 6 | t);
    if (v && lost[v].on) {
      Lost *o = &lost[v];
      int apart = !(o->bytes & bytes);
      y->taken++; y->apart += apart; o->on = 0;
      u64 key = 1 | (u64)apart << 1 | (u64)t << 2 | (u64)o->by << 8 | (u64)(field & 255) << 14 | (u64)(o->field & 255) << 22 | (u64)group << 30 | (u64)o->group << 42;
      u32 *p = map_at(&pair_of, key);
      if (!*p) { if (npairs >= paircap) pairs = grow(pairs, (paircap = paircap ? paircap * 2 : 1024) * sizeof(Pair)); pairs[npairs] = (Pair){key, 0, elem, o->elem}; *p = npairs++; }
      pairs[*p].n++;
      u32 *f = map_at(&fought, line + 1); if (!*f) { *f = 1; lines_fought++; }
    }
  }
  Way old = s[ways - 1];
  if (s[ways - 1].line) { if (threads_seen > 1) *holder(s[ways - 1].line) &= ~(1ull << t); out_of(&s[ways - 1]); }
  memmove(s + 1, s, (ways - 1) * sizeof *s);
  s[0] = (Way){line, bytes, (u16)group, (u16)w};
  if (threads_seen > 1) *holder(line) |= 1ull << t;
  if (!lru(&l2, line)) {
    y->l2++; y->follow2 += follow;
    if (gaps) { u32 *v = map_at(&ever, line + 1); if (!*v) { *v = 1; y->unsure++; } }
  }
  if (old.line && old.changed) lru(&l2, old.line);
}
static void one(int t, u64 a, int n, int w, Tally *y, Walk *k, int group, int field, u64 elem) {
  while (n > 0) {
    int m = 128 - (a & 127); if (m > n) m = n;
    if (!lru(&tlb[t], a >> 14)) { y->tlb++; if (!lru(&tlb2[t], a >> 14)) y->walk++; }
    touch(t, a, m, w, y, k, group, field, elem);
    a += m; n -= m;
  }
}

/* ---- another layout: where a byte of a block would be */
static u64 far = 1ull << 45;
static u64 fresh(Block *x, Group *q, int part) {
  if (!x->fresh) { x->fresh = grab(q->parts * 8); for (int i = 0; i < q->parts; i++) x->fresh[i] = ~0ull; }
  if (x->fresh[part] == ~0ull) {
    u64 n = (x->size - (x->size >= (u64)q->header ? q->header : 0)) / q->stride, like = q->align ? 0 : x->addr & 127;
    if (n < 2) {                                /* one thing in a block of its own: the blocks keep their distances, as many times smaller or larger */
      u64 was = ((x->size + 15) & ~15ull), is = ((q->psize[part] + (part ? 0 : q->header) + 15) & ~15ull);
      if (q->align) { was = was < 16 ? 16 : was; is = (is + q->align - 1) / q->align * q->align; }
      x->fresh[part] = (1ull << 46) + ((u64)(q->group * 64 + part) << 37) + (x->addr & ((1ull << 36) - 1)) / (was ? was : 16) * (is ? is : 16);
    } else { far = (far + 16383) & ~127ull; x->fresh[part] = far + like; far += (n + 1) * q->psize[part] + 256; }
  }
  return x->fresh[part];
}

/* ---- the run */
static Event *ev; static u64 nev, ev_at;
static u64 clock_;
static void freed(Block *x, u32 when) {
  if (!x->live) return;
  x->live = 0;
  Sum *s = &sum[x->group];
  s->live--; s->livebytes -= x->size; s->dead++;
  u32 life = when - x->born;
  s->life += life;
}
static void close_block(Block *x) {
  Sum *s = &sum[x->group];
  if (!x->rd) { if (x->kind != FRAME && !x->count) s->untouched += x->size; return; }
  u64 unread = 0, never = 0;
  for (u64 i = 0; i < x->size; i++) { int r = x->rd[i >> 3] >> (i & 7) & 1, w = x->wr[i >> 3] >> (i & 7) & 1; unread += w && !r; never += !w && !r; }
  s->unread += unread; s->untouched += never; s->writes_only += unread == x->size;
  free(x->rd); free(x->wr); x->rd = x->wr = 0;
}
static void events_to(u32 when) {
  for (; ev_at < nev && ev[ev_at].when <= when; ev_at++) {
    Event *e = &ev[ev_at];
    if (e->kind == MARK) { if (!loop_sp || e->thread == loop_thread || loop_thread < 0) loop_sp = e->addr; continue; }
    if (e->kind == FREE) { u32 id = block_at(e->addr); if (id && b[id].addr == e->addr) { freed(&b[id], e->when); close_block(&b[id]); } continue; }
    if (nb >= bcap) b = grow(b, (bcap = bcap ? bcap * 2 : 65536) * sizeof(Block));
    Block *x = &b[nb];
    *x = (Block){.addr = e->addr, .size = e->size, .born = e->when, .born_at = clock_, .thread = e->thread, .kind = e->kind, .live = 1};
    if (e->kind == FRAME) { x->func = (u32)e->more; x->fp = e->more >> 32; x->group = 0; }
    else {
      if (loops) loop_forget(e->addr, e->size);
      x->stack = (u32)e->more; x->group = stack_group[x->stack];
      Sum *s = &sum[x->group];
      if (!s->blocks) s->first = e->when;
      s->last = e->when;
      s->blocks++; s->bytes += e->size; s->live++; s->livebytes += e->size;
      if (s->live > s->peak) s->peak = s->live;
      if (s->livebytes > s->peakbytes) s->peakbytes = s->livebytes;
      if (e->size > s->biggest) s->biggest = e->size;
    }
    cover(e->addr, e->addr + (e->size ? e->size : 1), nb++);
  }
}
typedef struct { Head h; Rec *r; u32 at; } Run;
static int turns(Group *q, u32 pc) { if (!q->nonly) return 1; for (int i = 0; i < q->nonly; i++) if (q->only[i] == pc) return 1; return 0; }
static int run_order(const void *a, const void *c) { const Run *x = a, *y = c; return x->r[0].when < y->r[0].when ? -1 : x->r[0].when > y->r[0].when; }
/* naming: the offsets each place uses in the blocks of a stack */
typedef struct { u64 key, n; u32 size, k; u64 off[8]; } Use;
static Use *use; static u32 nuse = 1, usecap; static Map use_of;

static void slurp(const char *dir, const char *name, void **p, u64 *n) {
  char s[1200]; struct stat st;
  snprintf(s, sizeof s, "%s/%s", dir, name);
  int f = open(s, O_RDONLY);
  if (f < 0 || fstat(f, &st)) { fprintf(stderr, "can't read %s\n", name); exit(2); }
  *n = st.st_size; *p = *n ? mmap(0, *n, PROT_READ, MAP_PRIVATE, f, 0) : 0;
}
static void plan(void) {
  static char s[1 << 20];
  while (fgets(s, sizeof s, stdin)) {
    char *p = s + 1;
#define NEXT strtoll(p, &p, 0)
    if (*s == 'C') { sets = NEXT; ways = NEXT; l2lines = NEXT; t1 = NEXT; t2 = NEXT; }
    if (*s == 'G') { int i = NEXT; if (i >= MAXG) exit(4); if (i >= groups) groups = i + 1; naming = 1; g[i].group = i; g[i].stride = NEXT; g[i].header = NEXT; g[i].fields = NEXT; }
    if (*s == 'B') { Group *q = &g[NEXT]; q->of = grab(q->stride); for (int at = 0; at < q->stride;) { int f = NEXT, n = NEXT; if (n <= 0) break; while (n-- && at < q->stride) q->of[at++] = f; } }
    if (*s == 'L') { loops = 1; unit = NEXT; }
    if (*s == 'S') { int k = NEXT; stack_group[k & 65535] = NEXT; }
    if (*s == 'V') { if (!(nvars & 1023)) vars = grow(vars, (nvars + 1024) * sizeof *vars); vars[nvars].lo = NEXT; vars[nvars].size = NEXT; vars[nvars++].group = NEXT; }
    if (*s == 'F') { if (!(nlocals & 1023)) locals = grow(locals, (nlocals + 1024) * sizeof *locals); Local *l = &locals[nlocals++]; l->lo = NEXT; l->hi = NEXT; l->fp = NEXT; l->at = NEXT; l->size = NEXT; l->group = NEXT; }
    if (*s == 'N') { Group *q = &g[NEXT]; q->align = NEXT; q->pointer = NEXT; q->parts = NEXT; q->psize = grab(q->parts * sizeof(int)); for (int i = 0; i < q->parts; i++) q->psize[i] = NEXT; q->part = grab(q->stride); q->at = grab(q->stride * 4ull); }
    if (*s == 'Q') { Group *q = &g[NEXT]; for (int at = 0; at < q->stride;) { int part = NEXT, off = NEXT, n = NEXT; if (n <= 0) break; while (n-- && at < q->stride) { q->part[at] = part; q->at[at++] = off++; } } }
    if (*s == 'T') { Group *q = &g[NEXT]; q->row = NEXT; q->elem = NEXT; for (u32 pc; (pc = NEXT);) { q->only = grow(q->only, (q->nonly + 1) * sizeof(u32)); q->only[q->nonly++] = pc; } }
  }
  qsort(vars, nvars, sizeof *vars, by_lo);
}

int main(int argc, char **argv) {
  void *p; u64 n;
  if (argc < 2) return 2;
  plan();
  slurp(argv[1], "events.bin", &p, &n);
  nev = n / sizeof(Event); ev = grab(n);
  if (n) memcpy(ev, p, n);
  /* the threads' clocks agree, but what one wrote down later can be a tick older: put in order, without mixing equals */
  for (u64 i = 1; i < nev; i++) { Event e = ev[i]; u64 j = i; while (j && ev[j - 1].when > e.when) { ev[j] = ev[j - 1]; j--; } ev[j] = e; }
  slurp(argv[1], "trace.bin", &p, &n);
  Run *runs = 0; u32 nr = 0; u64 records = 0; u64 most[THREADS] = {0}, kept[THREADS] = {0};
  for (u64 at = 0; at + sizeof(Head) <= n;) {
    Head *h = (Head *)((char *)p + at);
    if (!(nr & 255)) runs = grow(runs, (nr + 256) * sizeof *runs);
    runs[nr++] = (Run){*h, (Rec *)(h + 1), 0};
    int t = h->thread % THREADS; kept[t]++; if (h->index >= most[t]) most[t] = h->index + 1;
    if (t >= threads_seen) threads_seen = t + 1;
    records += h->count; at += sizeof(Head) + (u64)h->count * sizeof(Rec);
  }
  for (int i = 0; i < THREADS; i++) gaps |= kept[i] != most[i];
  if (nr) qsort(runs, nr, sizeof *runs, run_order);
  for (int i = 0; i < threads_seen; i++) { l1[i] = grab(sizeof(Way) * sets * ways); lru_new(&tlb[i], t1); lru_new(&tlb2[i], t2); }
  lru_new(&l2, l2lines);
  visits = grab(8192 * sizeof *visits);
  u32 open[512], no = 0, next = 0;
  u64 parts = records >> 20 ? records >> 20 : 1, each = records / (parts < 8 ? (parts = 8) : parts) + 1;      /* the run in parts, to see how much the answer moves from one to another */
  u64 *pacc = grab(MAXG * parts * 8), *pmiss = grab(MAXG * parts * 8);
  while (1) {
    while (next < nr && no < 512 && (!no || runs[next].r[0].when <= runs[open[0]].r[runs[open[0]].at].when || no < 1)) open[no++] = next++;
    if (!no) break;
    u32 k = 0;
    for (u32 i = 1; i < no; i++) if (runs[open[i]].r[runs[open[i]].at].when < runs[open[k]].r[runs[open[k]].at].when) k = i;
    if (next < nr && no < 512 && runs[next].r[0].when < runs[open[k]].r[runs[open[k]].at].when) { open[no++] = next++; continue; }
    Run *r = &runs[open[k]];
    /* go on with this thread until another one's next access is older */
    u32 until = MANY;
    for (u32 i = 0; i < no; i++) if (i != k && runs[open[i]].r[runs[open[i]].at].when < until) until = runs[open[i]].r[runs[open[i]].at].when;
    if (next < nr && runs[next].r[0].when < until) until = runs[next].r[0].when;
    int t = r->h.thread % THREADS;
    do {
      Rec x = r->r[r->at++];
      u64 a = ADDR(x.place), off = 0, base = 0; int size = BYTES(x.place), w = WRITES(x.place), group = 0;
      Block *q = 0;
      if (a < 4096) { if (ev_at < nev && ev[ev_at].when <= x.when) events_to(x.when); if (loops) loop_mark((int)a, t); continue; }
      if (ev_at < nev && ev[ev_at].when <= x.when) events_to(x.when);
      if (nvars && a >= vars[0].lo && a < vars[nvars - 1].lo + vars[nvars - 1].size) {
        int lo = 0, hi = nvars - 1;
        while (lo < hi) { int m = (lo + hi + 1) / 2; if (vars[m].lo <= a) lo = m; else hi = m - 1; }
        if (a < vars[lo].lo + vars[lo].size) { group = vars[lo].group; base = vars[lo].lo; off = a - base; static Block *gb; static int ngb; if (g[group].parts || g[group].row) { if (!gb) gb = grab(nvars * sizeof *gb), ngb = nvars; q = &gb[lo]; q->addr = base; q->size = vars[lo].size; } }
      }
      if (!group) {
        u32 id = block_at(a);
        if (id && a < b[id].addr + (b[id].size ? b[id].size : 1) && a >= b[id].addr) {
          q = &b[id]; base = q->addr; off = a - base; group = q->group; q->count++;
          if (q->kind == FRAME) {
            for (int i = 0; i < nlocals; i++) if (q->func >= locals[i].lo && q->func < locals[i].hi) { long at = locals[i].at + (locals[i].fp ? (long)q->fp : 0); if ((long)off >= at && off < at + locals[i].size) { group = locals[i].group; base += at; off -= at; break; } }
            if (g[group].parts || g[group].row) { static Map fm; static Block *fb; static u32 nfb = 1, fcap; u32 *v = map_at(&fm, base); if (!*v) { if (nfb >= fcap) fb = grow(fb, (fcap = fcap ? fcap * 2 : 1024) * sizeof *fb); fb[nfb] = (Block){.addr = base, .size = g[group].stride}; for (int i = 0; i < nlocals; i++) if (locals[i].group == group) fb[nfb].size = locals[i].size; *v = nfb++; } q = &fb[*v]; }
          } else if (q->size <= 1ull << 28 && !gaps) {
            if (!q->rd) { q->rd = grab(q->size / 8 + 32); q->wr = grab(q->size / 8 + 32); }
            u8 *m = w ? q->wr : q->rd;
            u64 bits = (size >= 64 ? ~0ull : (1ull << size) - 1), i = off;
            for (int left = size; left > 0; left -= 8, i += 8, bits >>= 8) { u32 v = (u32)(left >= 8 ? 255 : (1 << left) - 1) << (i & 7); m[i >> 3] |= v; m[(i >> 3) + 1] |= v >> 8; }
          }
          if (!naming && q->kind != FRAME) {
            u64 key = ((u64)q->stack << 32 | x.from) + 1;
            u32 *v = map_at(&use_of, key);
            if (!*v) { if (nuse >= usecap) use = grow(use, (usecap = usecap ? usecap * 2 : 1024) * sizeof *use); use[nuse] = (Use){key - 1, 0, (u32)size, 0, {0}}; *v = nuse++; }
            Use *z = &use[*v];
            z->n++;
            if (z->k < 8 && !(z->n & (z->n - 1))) z->off[z->k++] = off;
          }
        }
      }
      if (!naming) continue;
      Group *q_ = &g[group];
      int field = 0; u64 elem = 0; u32 in = 0; u64 mask = 1;
      clock_++;
      if (q_->stride && off >= (u64)q_->header) {
        off -= q_->header; elem = off / q_->stride; in = off % q_->stride;
        if (q_->of) {
          field = q_->of[in]; mask = 0;
          for (int i = 0; i < size; i++) mask |= 1ull << (q_->of[(in + i) % q_->stride] & 63);
        }
      } else if (q_->stride) { field = 255; mask = 0; }
      if (loops) { loop_access(a, size, w, x.from, t, group, field, elem); continue; }
      Tally *y = count((u64)group << 48 | (u64)field << 40 | (u64)t << 32 | x.from);
      y->n++; y->writes += w; y->bytes += size; y->atomics += ATOMIC(x.place);
      for (u64 m = mask & ~(1ull << (field & 63)); m && q_->of; m &= m - 1) { Tally *o = count(1ull << 63 | (u64)group << 48 | (u64)__builtin_ctzll(m) << 40 | (u64)t << 32 | x.from); o->n++; o->writes += w; }
      y = count((u64)group << 48 | (u64)field << 40 | (u64)t << 32 | x.from);
      /* how this instruction steps */
      u64 wk = ((u64)group << 40 | (u64)t << 32 | x.from) + 1;
      u32 *wv = map_at(&walk_of, wk);
      if (!*wv) { if (nwalk >= wcap) walk = grow(walk, (wcap = wcap ? wcap * 2 : 1024) * sizeof *walk); walk[nwalk] = (Walk){.key = wk - 1, .last = a}; *wv = nwalk++; }
      Walk *kk = &walk[*wv];
      if (kk->n++) {
        long step = (long)(a - kk->last); int i = 0, least = 0;
        for (; i < 8 && kk->times[i] && kk->step[i] != step; i++) if (kk->times[i] < kk->times[least]) least = i;
        if (i < 8) { kk->step[i] = step; kk->times[i]++; } else kk->times[least]--;
      }
      kk->last = a;
      /* which fields go together: one element, until it hasn't been used for a while */
      if (q_->of && mask) {
        u64 key = ((base + elem * q_->stride) << 6 | t) + 1;
        Visit *v = &visits[mix(key) & 8191];
        if (v->key == key && clock_ - v->last < 4096) v->mask |= mask;
        else { if (v->key) visited(v->group, v->mask); v->key = key; v->mask = mask; v->group = group; }
        v->last = clock_;
      }
      u64 before = y->l1;
      /* where it is, or would be */
      if (q_->parts && q && field != 255) {
        int done = 0;
        while (done < size) {
          u32 at = (in + done) % q_->stride; u64 el = elem + (in + done) / q_->stride; int part = q_->part[at], len = 1;
          while (done + len < size && (in + done + len) % q_->stride == at + len && q_->part[at + len] == part && q_->at[at + len] == q_->at[at] + len) len++;
          if (part && q_->pointer >= 0) { Tally *z = count((u64)group << 48 | 254ull << 40 | (u64)t << 32 | x.from); z->n++; one(t, fresh(q, q_, 0) + q_->pointer, 8, 0, z, 0, group, 254, el); }
          y = count((u64)group << 48 | (u64)field << 40 | (u64)t << 32 | x.from);
          one(t, fresh(q, q_, part) + (part || (q->size - q_->header) / q_->stride >= 2 ? 0 : q_->header) + el * q_->psize[part] + q_->at[at], len, w, y, kk, group, field, elem);
          done += len;
        }
      } else if (q_->row && q && q->size >= q_->row * 2 && turns(q_, x.from)) {
        u64 rows = q->size / q_->row, o = elem * q_->stride + in, row = o / q_->row, col = o % q_->row / q_->elem;
        if (!q->fresh) { q->fresh = grab(8); far = (far + 16383) & ~127ull; q->fresh[0] = far + (q->addr & 127); far += q->size + 256; }
        one(t, q->fresh[0] + (col * rows + row) * q_->elem + o % q_->elem, size, w, y, kk, group, field, elem);
      } else one(t, a, size, w, y, kk, group, field, elem);
      u64 pt = (clock_ - 1) / each; if (pt >= parts) pt = parts - 1;
      pacc[group * parts + pt]++; pmiss[group * parts + pt] += count((u64)group << 48 | (u64)field << 40 | (u64)t << 32 | x.from)->l1 - before;
    } while (r->at < r->h.count && r->r[r->at].when <= until);
    if (r->at == r->h.count) open[k] = open[--no];
  }
  events_to(MANY);
  for (u32 i = 1; i < nb; i++) if (b[i].kind != FRAME && b[i].live) close_block(&b[i]);
  printf("records %llu\ngaps %d\nthreads %d\n", records, gaps, threads_seen);
  if (!naming) {
    for (u32 i = 1; i < nuse; i++) { printf("use %llu %llu %llu %u", use[i].key >> 32, use[i].key & 0xffffffff, use[i].n, use[i].size); for (u32 k = 0; k < use[i].k; k++) printf(" %llu", use[i].off[k]); printf("\n"); }
    static struct { u64 n, lo, hi, bytes; } of[65536];
    for (u32 i = 1; i < nb; i++) if (b[i].kind != FRAME) { u32 s = b[i].stack; if (!of[s].n++ || b[i].size < of[s].lo) of[s].lo = b[i].size; if (b[i].size > of[s].hi) of[s].hi = b[i].size; of[s].bytes += b[i].size; }
    for (u32 s = 0; s < 65536; s++) if (of[s].n) printf("made %u %llu %llu %llu %llu\n", s, of[s].n, of[s].lo, of[s].hi, of[s].bytes);
    return 0;
  }
  for (int i = 0; i < 8192; i++) if (visits[i].key) visited(visits[i].group, visits[i].mask);
  if (loops) { loop_say(); return 0; }
  for (int i = 0; i < threads_seen; i++) for (int k = 0; k < sets * ways; k++) out_of(&l1[i][k]);
  for (u32 i = 1; i < ntally; i++) { Tally *y = &tally[i]; u64 k = tally_key[i]; printf("%s %llu %llu %llu %llu %llu %llu %llu %llu %llu %llu %llu %llu %llu %llu %llu %llu %llu\n", k >> 63 ? "also" : "tally", k >> 48 & 32767, k >> 40 & 255, k >> 32 & 255, k & 0xffffffff, y->n, y->writes, y->bytes, y->l1, y->l2, y->follow1, y->follow2, y->tlb, y->walk, y->unsure, y->taken, y->apart, y->atomics); }
  for (int i = 0; i < groups; i++) { Sum *s = &sum[i]; printf("sum %d %llu %llu %llu %llu %llu %llu %llu %llu %llu %llu %llu %llu %u %u\n", i, s->fetched, s->used, s->blocks, s->bytes, s->peak, s->peakbytes, s->biggest, s->unread, s->untouched, s->life, s->dead, s->writes_only, s->first, s->last); }
  for (u32 i = 1; i < nvisit; i++) printf("visit %d %llu %llu\n", vgroup[i], vmask[i], vcount[i]);
  for (u32 i = 1; i < nwalk; i++) { Walk *k = &walk[i]; printf("walk %llu %llu %llu %llu", k->key >> 40, k->key >> 32 & 255, k->key & 0xffffffff, k->n); for (int j = 0; j < 8; j++) if (k->times[j]) printf(" %ld %llu", k->step[j], k->times[j]); printf("\n"); }
  for (u32 i = 1; i < npairs; i++) { u64 k = pairs[i].key; printf("pair %llu %llu %llu %llu %llu %llu %llu %llu %llu %llu\n", k >> 30 & 4095, k >> 14 & 255, k >> 2 & 63, pairs[i].mine, k >> 42 & 4095, k >> 22 & 255, k >> 8 & 63, pairs[i].theirs, k >> 1 & 1, pairs[i].n); }
  printf("fought %llu\n", lines_fought);
  for (int i = 0; i < groups; i++) for (u64 k = 0; k < parts; k++) if (pacc[i * parts + k]) printf("part %d %llu %llu %llu\n", i, k, pacc[i * parts + k], pmiss[i * parts + k]);
  return 0;
}
