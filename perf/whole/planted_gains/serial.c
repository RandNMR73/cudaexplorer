// Three rounds: one thread prepares, then N threads work. Most time is in the work; most to gain is in the preparing.
#include "work.h"
#ifndef FASTER_prepare
#define FASTER_prepare 0
#endif
#ifndef FASTER_work
#define FASTER_work 0
#endif
static int threads = 3;

__attribute__((noinline)) static uint64_t prepare(uint64_t x) {
    CHAIN(x, STEPS(150000, FASTER_prepare));            // LINE prepare
    return x;
}
__attribute__((noinline)) static uint64_t part(uint64_t x, int of) {
    CHAIN(x, STEPS(300000 / of, FASTER_work));          // LINE work
    return x;
}
static void *worker(void *p) {
    fast_core();
    *(uint64_t *)p = part(*(uint64_t *)p, threads);
    return 0;
}
int main(int argc, char **argv) {
    if (argc > 1) threads = atoi(argv[1]);
    if (threads < 1 || threads > 64) return 2;
    uint64_t sum = 0, x[64];
    pthread_t t[64];
    fast_core();
    for (int round = 0; round < 3; round++) {
        uint64_t y = prepare(round);
        for (int i = 0; i < threads; i++) { x[i] = y + i; pthread_create(&t[i], 0, worker, &x[i]); }
        for (int i = 0; i < threads; i++) { pthread_join(t[i], 0); sum += x[i]; }
    }
    printf("%llu\n", (unsigned long long)sum);
}
