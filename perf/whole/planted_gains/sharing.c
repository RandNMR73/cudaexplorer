// N threads, each with a counter of its own. They stand side by side in one cache line, which the cores take from each other. -DFIXED gives each a line.
#include "work.h"
#include <stdatomic.h>
#ifdef FIXED
#define APART 32
#else
#define APART 1
#endif
static _Alignas(256) _Atomic uint64_t counts[64 * 32];
static int threads = 4;

__attribute__((noinline)) static void count(_Atomic uint64_t *c, uint64_t n) {
    for (uint64_t i = 0; i < n; i++) atomic_store_explicit(c, atomic_load_explicit(c, memory_order_relaxed) + (i & 3), memory_order_relaxed);       // LINE count
}
static void *worker(void *p) {
    fast_core();
    count(&counts[(uintptr_t)p * APART], 400000000 / threads);
    return 0;
}
int main(int argc, char **argv) {
    if (argc > 1) threads = atoi(argv[1]);
    if (threads < 1 || threads > 64) return 2;
    pthread_t t[64];
    uint64_t sum = 0;
    fast_core();
    for (intptr_t i = 0; i < threads; i++) pthread_create(&t[i], 0, worker, (void *)i);
    for (int i = 0; i < threads; i++) { pthread_join(t[i], 0); sum += counts[i * APART]; }
    printf("%llu\n", (unsigned long long)sum);
}
