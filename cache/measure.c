/* measure.c: what one load costs on this Mac, over memory laid out so that the answer shows one thing about its caches. measure.py builds and runs it.

     measure P|E latency ROUNDS KB...          each size: one place a line, in random order; and a page at a time in random order, which leaves the TLB out
     measure P|E order ROUNDS KB:WINDOW:PAGES...
                                               KB of lines spread evenly over PAGES pages (0: as few as hold them). All lines of WINDOW pages in random order, then the next
                                               WINDOW (0: all in one). The same lines and another window is another order; the same lines over more pages is the TLB alone
                                               BUSY=N in the environment keeps N other cores awake meanwhile
     measure P|E half ROUNDS KB:GAP:OFFSET...  KB of lines in random order, two words of each, OFFSET bytes apart, the second after GAP lines have had their first. GAP 0: one word a line,
                                               in the first half of the line (OFFSET 0) or in the first on one page and the second on the next (OFFSET 64)
     measure P|E pages ROUNDS N...             one line in each of N pages, in random order: what the TLB costs
     measure P|E ways ROUNDS STRIDE MOST       1 to MOST lines STRIDE bytes apart: where they stop fitting is the number of ways
     measure P|E group TRIES MB START           the ways of the second cache: the fewest lines that push another one out, found by trying
     measure P|E stride ROUNDS LINES...        loads LINES lines apart (backwards if negative) through 192 MB, each waiting for the one before
     measure P|E across ROUNDS                 page after page in a row, or in random order, each read from its first line to its last
     measure P|E read|write THREADS MB...      bytes a second, all threads together
     measure P|E pass P|E                      one line handed from core to core and back

   One JSON line a sample. macOS counts each thread's own cycles, the two kinds of core apart; a sample that moved to the other kind is thrown away. */
#include <mach/mach_time.h>
#include <pthread.h>
#include <pthread/qos.h>
#include <stdatomic.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mman.h>
#include <time.h>
typedef uint64_t u64;
extern int thread_selfcounts(uint32_t type, void *buf, size_t size);          /* xnu's sys/resource_private.h: instructions, cycles; P then E */
enum { LINE = 128, PAGE = 16384 };
static int slow;                                                              /* on efficiency cores */
static u64 seed = 88172645463325252ull;
static u64 rnd(void) { seed ^= seed << 13; seed ^= seed >> 7; seed ^= seed << 17; return seed; }
static void kind(int e) { pthread_set_qos_class_self_np(e ? QOS_CLASS_BACKGROUND : QOS_CLASS_USER_INTERACTIVE, 0); }
static char *memory(u64 bytes) {
  char *m = mmap(0, bytes + PAGE, PROT_READ | PROT_WRITE, MAP_ANON | MAP_PRIVATE, -1, 0);
  if (m == MAP_FAILED) { fprintf(stderr, "no memory\n"); exit(2); }
  for (u64 i = 0; i < bytes; i += 8) *(u64 *)(m + i) = rnd();                 /* no two loads give the same value, so none can be guessed */
  return m;
}
static void shuffle(uint32_t *o, u64 n) { for (u64 i = n; i > 1; i--) { u64 j = rnd() % i; uint32_t t = o[i - 1]; o[i - 1] = o[j]; o[j] = t; } }
static u64 now(void) { return clock_gettime_nsec_np(CLOCK_UPTIME_RAW); }
static u64 cpu(void) { return clock_gettime_nsec_np(CLOCK_THREAD_CPUTIME_ID); }

/* places[] is a ring; each holds the distance of the next from the start of the memory, not a pointer a prefetcher could follow */
static u64 link_up(char *m, const uint32_t *line, u64 n) {
  for (u64 i = 0; i < n; i++) *(u64 *)(m + (u64)line[i] * LINE) = (u64)line[(i + 1) % n] * LINE;
  return (u64)line[0] * LINE;
}
static u64 walk(char *m, u64 at, u64 loads) {
  for (u64 i = loads / 8; i; i--)
    __asm__ volatile("ldr %0,[%1,%0]\nldr %0,[%1,%0]\nldr %0,[%1,%0]\nldr %0,[%1,%0]\nldr %0,[%1,%0]\nldr %0,[%1,%0]\nldr %0,[%1,%0]\nldr %0,[%1,%0]\n" : "+r"(at) : "r"(m) : "memory");
  return at;
}
typedef struct { double cycles, ns; int core; } Cost;                          /* core: which one it ran on, or -1 if it moved */
static int core(void) { size_t n = 99; pthread_cpu_number_np(&n); return (int)n; }
#define COUNT(body, loads, out) do { \
  int c_ = core(); u64 a_[4], b_[4], t_ = cpu(); thread_selfcounts(2, a_, sizeof a_); body; thread_selfcounts(2, b_, sizeof b_); u64 u_ = cpu(); \
  int m_ = slow ? 2 : 0, o_ = 2 - m_; \
  (out).cycles = b_[o_ + 1] != a_[o_ + 1] ? 0 : (double)(b_[m_ + 1] - a_[m_ + 1]) / (loads); (out).ns = (double)(u_ - t_) / (loads); (out).core = core() == c_ ? c_ : -1; } while (0)
static Cost chase(char *m, u64 at, u64 lines) {
  Cost c = {0};
  u64 loads = lines < 60000 ? 120000 : lines * 2 < 400000 ? lines * 2 : 400000;
  loads &= ~7ull;
  at = walk(m, at, (lines < 800000 ? lines : 800000) + 8);
  for (int i = 0; i < 20 && !c.cycles; i++) COUNT(at = walk(m, at, loads), loads, c);
  __asm__ volatile("" :: "r"(at));
  return c;
}
static void say(const char *what, double x, Cost c) { if (c.cycles) printf("{\"what\":\"%s\",\"x\":%.0f,\"cycles\":%.3f,\"ns\":%.3f}\n", what, x, c.cycles, c.ns); }

static void latency(int rounds, int n, char **v) {
  u64 most = 0;
  for (int i = 0; i < n; i++) { u64 b = strtoull(v[i], 0, 10) << 10; if (b > most) most = b; }
  char *m = memory(most);
  uint32_t *o = malloc(most / LINE * 4), *p = malloc((most / PAGE + 1) * 4);
  for (int r = 0; r < rounds; r++) for (int i = 0; i < n; i++) {
    u64 bytes = strtoull(v[i], 0, 10) << 10, lines = bytes / LINE, pages = bytes / PAGE;
    for (u64 k = 0; k < lines; k++) o[k] = (uint32_t)k;
    shuffle(o, lines);
    say("random", bytes, chase(m, link_up(m, o, lines), lines));
    if (!pages) continue;
    for (u64 k = 0; k < pages; k++) p[k] = (uint32_t)k;
    shuffle(p, pages);
    for (u64 k = 0; k < pages; k++) { for (int j = 0; j < PAGE / LINE; j++) o[k * (PAGE / LINE) + j] = p[k] * (PAGE / LINE) + j; shuffle(o + k * (PAGE / LINE), PAGE / LINE); }
    say("page at a time", bytes, chase(m, link_up(m, o, pages * (PAGE / LINE)), pages * (PAGE / LINE)));
  }
}
/* BUSY=N in the environment: N other threads of the same kind that only count, and touch no memory. */
static int busy;
static void *spin(void *v) { kind(slow); for (;;) __asm__ volatile("add x9,x9,#1\nadd x9,x9,#1\nadd x9,x9,#1\nadd x9,x9,#1\n" ::: "x9"); return v; }
static void company(void) { const char *n = getenv("BUSY"); busy = n ? atoi(n) : 0; for (int i = 0; i < busy; i++) { pthread_t t; pthread_create(&t, 0, spin, 0); } }

/* Every round has fresh memory, as other physical pages may crowd L2 differently, and asks in another order, so that a slow moment doesn't fall on one case. */
static void order(int rounds, int n, char **v) {
  typedef struct { u64 lines, window, pages, per; } Case;
  Case *k = malloc(n * sizeof *k); uint32_t *turn = malloc(n * 4); u64 most = 0, many = 0;
  for (int i = 0; i < n; i++) {
    char *p; Case c = {0}; c.lines = strtoull(v[i], &p, 10) * 1024 / LINE; c.window = strtoull(p + 1, &p, 10); c.pages = strtoull(p + 1, 0, 10);
    if (!c.pages) c.pages = (c.lines + PAGE / LINE - 1) / (PAGE / LINE);
    c.per = c.lines / c.pages; c.lines = c.per * c.pages;
    if (!c.window || c.window > c.pages) c.window = c.pages;
    if (c.pages > most) most = c.pages;
    if (c.lines > many) many = c.lines;
    k[i] = c; turn[i] = (uint32_t)i;
  }
  uint32_t *o = malloc(many * 4), *p = malloc(most * 4);
  for (int r = 0; r < rounds; r++) {
    char *m = memory(most * PAGE);
    shuffle(turn, n);
    for (int i = 0; i < n; i++) {
      Case c = k[turn[i]]; u64 at = 0;
      for (u64 j = 0; j < c.pages; j++) p[j] = (uint32_t)j;
      shuffle(p, c.pages);
      for (u64 j = 0; j < c.pages; j++) {
        for (u64 l = 0; l < c.per; l++) o[at++] = p[j] * (PAGE / LINE) + (uint32_t)((l * (PAGE / LINE / c.per) + p[j] * 37) % (PAGE / LINE));
        if ((j + 1) % c.window == 0 || j + 1 == c.pages) { u64 from = j / c.window * c.window * c.per; shuffle(o + from, at - from); }
      }
      Cost q = chase(m, link_up(m, o, c.lines), c.lines);
      if (q.cycles) printf("{\"what\":\"order\",\"x\":%llu,\"window\":%llu,\"pages\":%llu,\"round\":%d,\"on_core\":%d,\"busy\":%d,\"cycles\":%.3f,\"ns\":%.3f}\n", c.lines * LINE, c.window, c.pages, r, q.core, busy, q.cycles, q.ns);
    }
    munmap(m, most * PAGE + PAGE);
  }
}
static void pages(int rounds, int n, char **v) {
  u64 most = 0;
  for (int i = 0; i < n; i++) { u64 k = strtoull(v[i], 0, 10); if (k > most) most = k; }
  char *m = memory(most * PAGE);
  uint32_t *o = malloc(most * 4);
  for (int r = 0; r < rounds; r++) for (int i = 0; i < n; i++) {
    u64 k = strtoull(v[i], 0, 10);
    for (u64 j = 0; j < k; j++) o[j] = (uint32_t)(j * (PAGE / LINE) + j * 37 % (PAGE / LINE));        /* another line in each page, so that they spread over the sets */
    shuffle(o, k);
    say("pages", k, chase(m, link_up(m, o, k), k));
  }
}
static void ways(int rounds, u64 stride, u64 most) {
  char *m = memory(stride * (most + 1));
  uint32_t *o = malloc(most * 4);
  for (int r = 0; r < rounds; r++) for (u64 k = 1; k <= most; k++) {
    for (u64 j = 0; j < k; j++) o[j] = (uint32_t)(j * stride / LINE);
    shuffle(o, k);
    say("lines", k, chase(m, link_up(m, o, k), k));
  }
}

/* Loads that go a fixed step on. The next place depends on what was loaded (times nothing), so each waits for the one before and shows its own latency. */
static u64 steps(char *m, u64 at, int64_t by, u64 loads) {
  u64 v = 0;
  for (; loads; loads--) __asm__ volatile("ldr %1,[%2,%0]\neor %1,%1,%1\nadd %0,%0,%3\nadd %0,%0,%1\n" : "+r"(at), "+r"(v) : "r"(m), "r"(by) : "memory");
  return at;
}
static void stride(int rounds, int n, char **v) {
  const u64 all = 192ull << 20;
  char *m = memory(all);
  for (int r = 0; r < rounds; r++) for (int i = 0; i < n; i++) {
    int64_t by = strtoll(v[i], 0, 10) * LINE; u64 far = by < 0 ? -by : by, each = (all - far) / far;
    u64 total = each < 40000 ? each : 40000;
    Cost c = {0}, sum = {0}; int got = 0;
    for (int s = 0; s < 12 && got < 4; s++) {                                  /* four runs, each from another line that hasn't been touched for long */
      u64 from = rnd() % (far / LINE) * LINE + (each - total ? rnd() % (each - total) * far : 0);
      if (by < 0) from += (total - 1) * far;
      COUNT(steps(m, from, by, total), total, c);
      if (c.cycles) { sum.cycles += c.cycles; sum.ns += c.ns; got++; }
    }
    if (got) { sum.cycles /= got; sum.ns /= got; say("stride", (double)by, sum); }
  }
}
static void across(int rounds) {
  const u64 n = 8192, each = PAGE / LINE;
  char *m = memory(n * PAGE);
  uint32_t *p = malloc(n * 4), *o = malloc(n * each * 4);
  for (int r = 0; r < rounds; r++) for (int mode = 0; mode < 3; mode++) {      /* pages in a row, shuffled, and lines shuffled too */
    for (u64 k = 0; k < n; k++) p[k] = (uint32_t)k;
    if (mode) shuffle(p, n);
    for (u64 k = 0; k < n; k++) { for (u64 j = 0; j < each; j++) o[k * each + j] = (uint32_t)(p[k] * each + j); if (mode == 2) shuffle(o + k * each, each); }
    say(mode == 0 ? "in a row" : mode == 1 ? "pages shuffled" : "lines shuffled too", mode, chase(m, link_up(m, o, n * each), n * each));
  }
}

/* The ways of a cache whose sets nobody can compute, because it goes by the physical address. All lines used stand at the same place in their
   page, so they compete for few sets. Lines are added until one more makes a whole group miss: that one and the ones that fill its set.
   Then lines are taken away as long as the group still misses. What is left is one more than the number of ways. */
static char *pool_;
static double round_trip(const uint32_t *set, u64 n) {                        /* cycles for one trip round these lines: the lowest of 5 */
  u64 at = link_up(pool_, set, n), trips = 16000 / n + 4, loads = (trips * n) & ~7ull; double low = 0;
  at = walk(pool_, at, 4 * n + 8);
  for (int i = 0; i < 5; i++) { Cost c; COUNT(at = walk(pool_, at, loads), loads, c); if (c.cycles && (!low || c.cycles < low)) low = c.cycles; }
  __asm__ volatile("" :: "r"(at));
  return low * n;
}
/* does `x` make the lines before it miss? asked until the answer has come out the same three times running, five times at most */
static int crowds(uint32_t *set, u64 n, uint32_t x, double want) {
  int yes = 0;
  for (int i = 0; i < 5; i++) {
    set[n] = x;
    double a = round_trip(set, n + 1), b = round_trip(set, n);
    if (a - b > want) { if (++yes == 3) return 1; } else if (i - yes >= 1) return 0;
  }
  return 0;
}
static void group(int tries, u64 mb, u64 start) {
  u64 n = (mb << 20) / PAGE; const double want = 500;
  pool_ = memory(mb << 20);
  uint32_t *all = malloc(n * 4), *set = malloc((n + 1) * 4), *rest = malloc((n + 1) * 4);
  for (int r = 0; r < tries; r++) {
    u64 line = rnd() % (PAGE / LINE), k = start, next = start; uint32_t extra = 0; int found = 0;
    for (u64 i = 0; i < n; i++) all[i] = (uint32_t)(i * (PAGE / LINE) + line);
    shuffle(all, n);
    memcpy(set, all, k * 4);
    double before = round_trip(set, k);
    for (; next < n; next++) {
      set[k] = all[next];
      double with = round_trip(set, k + 1);
      if (with - before > want && crowds(set, k, all[next], want)) { extra = all[next]; found = 1; break; }
      before = with; k++;
    }
    if (!found) { printf("{\"what\":\"group\",\"ways\":0,\"lines\":%llu}\n", k); continue; }
    u64 grown = k; int part = 8;
    for (u64 size = k / part; k > 1;) {
      int done = 0;
      if (size < 1) size = 1;
      for (u64 at = 0; at < k; at += size) {
        u64 j = 0, hi = at + size < k ? at + size : k;
        for (u64 i = 0; i < k; i++) if (i < at || i >= hi) rest[j++] = set[i];
        if (!j) continue;
        if (crowds(rest, j, extra, want)) { memcpy(set, rest, j * 4); k = j; done = 1; break; }
      }
      if (!done) { if (size == 1) break; size /= 2; }
    }
    set[k] = extra;
    double all_ = round_trip(set, k + 1) / (k + 1), fewer = round_trip(set, k) / k;
    printf("{\"what\":\"group\",\"ways\":%llu,\"lines\":%llu,\"with\":%.1f,\"without\":%.1f}\n", k, grown, all_, fewer); fflush(stdout);
  }
}

typedef struct { int write, i; char *m; u64 bytes; double rate, cycles; } Stream;
static _Atomic int ready, go_;
static void *stream(void *x) {
  Stream *s = x; kind(slow);
  s->m = memory(s->bytes);
  atomic_fetch_add(&ready, 1);
  while (!atomic_load(&go_)) {}
  u64 t = now(), done = 0, a[4], b[4];
  thread_selfcounts(2, a, sizeof a);
  while (now() - t < 250000000) {
    for (u64 k = 0; k < (s->bytes < 1 << 20 ? 64 : 1); k++) {
      char *p = s->m, *e = p + s->bytes;
      if (s->write) for (; p < e; p += 128) __asm__ volatile("stp q0,q1,[%0]\nstp q0,q1,[%0,#32]\nstp q0,q1,[%0,#64]\nstp q0,q1,[%0,#96]\n" :: "r"(p) : "memory");
      else for (; p < e; p += 128) __asm__ volatile("ldp q0,q1,[%0]\nldp q0,q1,[%0,#32]\nldp q0,q1,[%0,#64]\nldp q0,q1,[%0,#96]\n" :: "r"(p) : "v0", "v1", "memory");
      done += s->bytes;
    }
  }
  thread_selfcounts(2, b, sizeof b);
  s->rate = (double)done / (now() - t); s->cycles = (double)done / (b[slow ? 3 : 1] - a[slow ? 3 : 1] + 1);
  munmap(s->m, s->bytes + PAGE);
  return 0;
}
static void streams(int write, int threads, int n, char **v) {
  for (int r = 0; r < 3; r++) for (int i = 0; i < n; i++) {
    Stream s[16]; pthread_t th[16]; double sum = 0, each = 0;
    atomic_store(&ready, 0); atomic_store(&go_, 0);
    for (int k = 0; k < threads; k++) { s[k] = (Stream){.write = write, .i = k, .bytes = (u64)(atof(v[i]) * 1048576)}; pthread_create(&th[k], 0, stream, &s[k]); }
    while (atomic_load(&ready) < threads) {}
    atomic_store(&go_, 1);
    for (int k = 0; k < threads; k++) { pthread_join(th[k], 0); sum += s[k].rate; each += s[k].cycles / threads; }
    printf("{\"what\":\"%s\",\"threads\":%d,\"x\":%.0f,\"gbs\":%.2f,\"bytes_per_cycle\":%.2f}\n", write ? "write" : "read", threads, atof(v[i]) * 1048576, sum, each); fflush(stdout);
  }
}

static struct { _Atomic u64 v; char pad[PAGE - 8]; } ball __attribute__((aligned(16384)));
static int other;
static void *back(void *x) { (void)x; kind(other); for (u64 want = 1; want < 400001; want += 2) { while (atomic_load_explicit(&ball.v, memory_order_acquire) != want) {} atomic_store_explicit(&ball.v, want + 1, memory_order_release); } return 0; }
static void pass(void) {
  for (int r = 0; r < 7; r++) {
    pthread_t th; atomic_store(&ball.v, 0); pthread_create(&th, 0, back, 0);
    u64 t0 = 0, a[4], b[4];
    for (u64 k = 0; k < 400000; k += 2) {
      if (k == 100000) { t0 = now(); thread_selfcounts(2, a, sizeof a); }
      atomic_store_explicit(&ball.v, k + 1, memory_order_release);
      while (atomic_load_explicit(&ball.v, memory_order_acquire) != k + 2) {}
    }
    u64 t1 = now(); thread_selfcounts(2, b, sizeof b);
    pthread_join(th, 0);
    Cost c = {(double)(b[slow ? 3 : 1] - a[slow ? 3 : 1]) / 300000, (double)(t1 - t0) / 300000, core()};
    if (b[slow ? 1 : 3] != a[slow ? 1 : 3]) continue;
    say(other ? "to E" : "to P", 1, c);
  }
}

/* What one place in a line brings with it. If a second word costs as much as the first however long one waits, the first cache didn't get it with the first. */
static void half(int rounds, int n, char **v) {
  int turn[64]; if (n > 64) n = 64;
  for (int r = 0; r < rounds; r++) {
    for (int i = 0; i < n; i++) turn[i] = i;
    for (int i = n; i > 1; i--) { int j = (int)(rnd() % (u64)i), t = turn[i - 1]; turn[i - 1] = turn[j]; turn[j] = t; }
    for (int i = 0; i < n; i++) {
      char *p; u64 lines = strtoull(v[turn[i]], &p, 10) * 1024 / LINE, gap = strtoull(p + 1, &p, 10), off = strtoull(p + 1, 0, 10), at = 0;
      char *m = memory(lines * LINE); uint32_t *o = malloc(lines * 4); u64 *place = malloc(lines * 16);
      for (u64 j = 0; j < lines; j++) o[j] = (uint32_t)j;
      shuffle(o, lines);
      if (!gap) for (u64 j = 0; j < lines; j++) place[at++] = (u64)o[j] * LINE + (off && o[j] / (PAGE / LINE) % 2 ? off : 0);
      else for (u64 j = 0; j < lines; j += gap) for (int second = 0; second < 2; second++) for (u64 k = j; k < j + gap && k < lines; k++) place[at++] = (u64)o[k] * LINE + (second ? off : 0);
      for (u64 j = 0; j < at; j++) *(u64 *)(m + place[j]) = place[(j + 1) % at];
      Cost q = chase(m, place[0], at);
      if (q.cycles) printf("{\"what\":\"half\",\"x\":%llu,\"gap\":%llu,\"offset\":%llu,\"round\":%d,\"on_core\":%d,\"cycles\":%.3f,\"ns\":%.3f}\n", lines * LINE, gap, off, r, q.core, q.cycles, q.ns);
      free(place); free(o); munmap(m, lines * LINE + PAGE);
    }
  }
}
int main(int c, char **v) {
  if (c < 4) return 2;
  setvbuf(stdout, 0, _IOLBF, 0);
  slow = v[1][0] == 'E'; kind(slow);
  const char *w = v[2]; int k = atoi(v[3]);
  if (!strcmp(w, "latency")) latency(k, c - 4, v + 4);
  else if (!strcmp(w, "order")) company(), order(k, c - 4, v + 4);
  else if (!strcmp(w, "half")) half(k, c - 4, v + 4);
  else if (!strcmp(w, "pages")) pages(k, c - 4, v + 4);
  else if (!strcmp(w, "ways")) ways(k, strtoull(v[4], 0, 10), strtoull(v[5], 0, 10));
  else if (!strcmp(w, "group")) group(k, strtoull(v[4], 0, 10), strtoull(v[5], 0, 10));
  else if (!strcmp(w, "stride")) stride(k, c - 4, v + 4);
  else if (!strcmp(w, "across")) across(k);
  else if (!strcmp(w, "read") || !strcmp(w, "write")) streams(w[0] == 'w', k, c - 4, v + 4);
  else if (!strcmp(w, "pass")) { other = v[3][0] == 'E'; pass(); }
  else return 2;
  return 0;
}
