/* One program for each way to be slow, for a real Linux machine: slow KIND, about two seconds each. programs.sh records them all.
   KIND is chase (memory), guess (branch), chain (dependency), lock (sync), nap (waiting), disk (storage), pages (system), crowd (system), add (compute). */
#include <pthread.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#include <unistd.h>

static volatile uint64_t keep;
static double now(void) { struct timespec t; clock_gettime(CLOCK_MONOTONIC, &t); return t.tv_sec + t.tv_nsec * 1e-9; }
static uint64_t next(uint64_t *s) { *s ^= *s << 13; *s ^= *s >> 7; *s ^= *s << 17; return *s; }
static double until;

__attribute__((noinline)) static void chase(void) {          /* each load needs the one before it, and nearly every one goes to main memory */
    size_t n = (size_t)256 << 17;                               /* 256 MB of 8-byte links */
    uint64_t *to = malloc(n * 8), s = 88172645463325252ull, at = 0;
    if (!to) exit(1);
    for (size_t i = 0; i < n; i++) to[i] = i;
    for (size_t i = n - 1; i; i--) { size_t j = next(&s) % i; uint64_t t = to[i]; to[i] = to[j]; to[j] = t; }      /* one ring through all of them */
    for (until = now() + 6; now() < until;) for (int i = 0; i < 100000; i++) at = to[at];
    keep = at;
}
__attribute__((noinline)) static uint64_t pick(const uint8_t *v, size_t n) {
    uint64_t sum = 0;
    for (size_t i = 0; i < n; i++) { if (v[i] & 1) { sum += v[i]; __asm__ volatile("" : "+r"(sum)); } else { sum ^= i; __asm__ volatile("" : "+r"(sum)); } }
    return sum;
}
static void guess(void) {                                       /* a coin toss in every step */
    static uint8_t v[32768];
    uint64_t s = 88172645463325252ull;
    while (now() < until) { for (size_t i = 0; i < sizeof v; i++) v[i] = next(&s) >> 33; for (int r = 0; r < 4; r++) keep += pick(v, sizeof v); }
}
__attribute__((noinline)) static void chain(void) {          /* each addition waits for the last one */
    double x = 1;
    while (now() < until) for (int i = 0; i < 1000000; i++) { x += 1e-9; __asm__ volatile("" : "+m"(x)); }
    keep = (uint64_t)x;
}
__attribute__((noinline)) static void add(void) {            /* short, independent and in the first cache */
    static uint32_t v[2048];
    while (now() < until) for (int r = 0; r < 1000; r++) { for (int i = 0; i < 2048; i++) v[i] += i ^ r; __asm__ volatile("" : : "r"(v) : "memory"); }
    keep = v[7];
}
static pthread_mutex_t one = PTHREAD_MUTEX_INITIALIZER;
static void *locked(void *x) {                                  /* four threads, one lock, and its holder asleep: nobody runs */
    while (now() < until) { pthread_mutex_lock(&one); usleep(5000); pthread_mutex_unlock(&one); usleep(50); }
    return x;
}
static void *spin(void *x) { uint64_t n = 0; while (now() < until) n++; keep += n; return x; }
static void threads(int n, void *(*f)(void *)) {
    pthread_t t[512];
    if (n > 512) n = 512;
    for (int i = 0; i < n; i++) if (pthread_create(&t[i], NULL, f, NULL)) exit(1);
    for (int i = 0; i < n; i++) pthread_join(t[i], NULL);
}
static void disk(void) {                                        /* small writes, each one waited for */
    char name[] = "slow.XXXXXX", b[4096];
    int f = mkstemp(name);
    if (f < 0) exit(1);
    unlink(name);
    memset(b, 7, sizeof b);
    while (now() < until) if (pwrite(f, b, sizeof b, 0) < 0 || fsync(f)) exit(1);
}
static void pages(void) {                                       /* fresh memory again and again, so the kernel clears page after page */
    while (now() < until) { size_t n = (size_t)64 << 20; char *p = malloc(n); if (!p) exit(1); for (size_t i = 0; i < n; i += 4096) p[i] = 1; keep += p[n / 2]; free(p); }
}
int main(int argc, char **argv) {
    const char *k = argc > 1 ? argv[1] : "";
    until = now() + 2;
    if (!strcmp(k, "chase")) chase();
    else if (!strcmp(k, "guess")) guess();
    else if (!strcmp(k, "chain")) chain();
    else if (!strcmp(k, "add")) add();
    else if (!strcmp(k, "lock")) threads(4, locked);
    else if (!strcmp(k, "crowd")) threads(4 * (int)sysconf(_SC_NPROCESSORS_ONLN), spin);
    else if (!strcmp(k, "nap")) while (now() < until) usleep(100000);
    else if (!strcmp(k, "disk")) disk();
    else if (!strcmp(k, "pages")) pages();
    else { fprintf(stderr, "slow chase|guess|chain|add|lock|crowd|nap|disk|pages\n"); return 2; }
    return 0;
}
