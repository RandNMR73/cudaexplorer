/* Runs a function on this Mac: `run probe` watches every load and store and prints how much of each buffer was touched; `run target` and
   `run reference` write what it left to out.bin. In probe each buffer has empty space around it, so that going past its end is seen, not fatal. */
#include <signal.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mman.h>
#include <unistd.h>
#include "shared.h"
#define SPACE ((size_t)8 << 30)
#define PAD ((size_t)64 << 10)
void em_setup(void), em_target(void), em_reference(void), em_dump(void);
static char *pool;
static size_t used;
static int probing, watching;
static FILE *file;
static void em_out(const void *p, unsigned n) { fwrite(p, 1, n, file); }
static Block **all;
static size_t many, room;

static void *em_room(size_t bytes, Block **b) {
  *b = malloc(sizeof **b);
  size_t pad = probing ? PAD : 0, at = (used + pad + 15) & ~(size_t)15;
  used = at + bytes + pad;
  if (used > SPACE) { puts("it needs more than 8 GB with these inputs."); exit(9); }
  if (many == room) all = realloc(all, (room = room * 2 + 64) * sizeof *all);
  all[many++] = *b;
  return pool + at;
}

static int64_t low[MOST], high[MOST];
static void touch(const char *p, size_t n) {
  static size_t hit;
  if (!watching || p < pool || p >= pool + used) return;
  size_t a = 0, z = many;
  if (!(p >= (char *)all[hit]->at - PAD && p < (char *)all[hit]->at + all[hit]->count * all[hit]->size + PAD)) {
    while (z - a > 1) { size_t m = (a + z) / 2; if ((char *)all[m]->at - PAD <= p) a = m; else z = m; }
    hit = a;
  }
  Block *b = all[hit];
  int64_t from = p - (char *)b->at, to = (from + (int64_t)n + (int64_t)b->size - 1) / (int64_t)b->size;
  if (from < low[b->site]) low[b->site] = from;
  if (to > high[b->site]) high[b->site] = to;
  if (to > (int64_t)b->count) { printf("it goes past %zu elements of a buffer.\n", b->count); fflush(stdout); _exit(9); }
}
#define SEEN(n) void __sanitizer_cov_load##n(void *p) { touch(p, n); } void __sanitizer_cov_store##n(void *p) { touch(p, n); }
SEEN(1) SEEN(2) SEEN(4) SEEN(8) SEEN(16)
void __sanitizer_cov_trace_pc_guard_init(uint32_t *a, uint32_t *z) { (void)a; (void)z; }
void __sanitizer_cov_trace_pc_guard(uint32_t *g) { (void)g; }

static void caught(int sig, siginfo_t *i, void *c) {
  char text[120];
  (void)c;
  int n = sig == SIGFPE ? snprintf(text, sizeof text, "it divided a whole number by zero with these inputs.\n")
                        : snprintf(text, sizeof text, "it used the address %p, which is in none of its buffers.\n", i->si_addr);
  write(1, text, (size_t)n);
  _exit(9);
}

int main(int argc, char **argv) {
  static char stack[65536];
  stack_t alt = {.ss_sp = stack, .ss_size = sizeof stack};
  sigaltstack(&alt, 0);
  struct sigaction s = {.sa_sigaction = caught, .sa_flags = SA_SIGINFO | SA_ONSTACK};
  sigaction(SIGSEGV, &s, 0); sigaction(SIGBUS, &s, 0); sigaction(SIGFPE, &s, 0);
  FILE *f = fopen("in.bin", "rb");
  if (argc != 2 || !f || fread(args, sizeof args, 1, f) != 1) return 64;
  probing = !strcmp(argv[1], "probe");
  pool = mmap(0, SPACE, PROT_READ | PROT_WRITE, MAP_ANON | MAP_PRIVATE | MAP_NORESERVE, -1, 0);
  if (pool == MAP_FAILED) return 65;
  em_setup();
  watching = probing;
  if (strcmp(argv[1], "reference")) em_target(); else em_reference();
  watching = 0;
  if (probing) { for (int i = 0; i < MOST; i++) if (high[i] || low[i]) printf("site %d %lld %lld\n", i, (long long)low[i], (long long)high[i]); return 0; }
  file = fopen("out.bin", "wb");
  if (!file) return 66;
  em_dump(); em_flush(); fclose(file);
  return 0;
}
