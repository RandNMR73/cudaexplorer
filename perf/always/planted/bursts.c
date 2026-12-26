// Works in short bursts and sleeps in between: about 8 ms, of which first() does three parts and then() one, then 25 ms of sleep. ./bursts ROUNDS
// ./bursts ROUNDS 4 does a quarter of the work and sleeps 4 ms, so it wakes more often than the recorder looks.
// It prints what its own thread's clock says each took, in ns.
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <time.h>
#include <unistd.h>

static uint64_t used(void) { return clock_gettime_nsec_np(CLOCK_THREAD_CPUTIME_ID); }
__attribute__((noinline)) static uint64_t first(uint64_t x, int less) {
    for (int i = 0; i < 6000000 / less; i++) x = x * 6364136223846793005ull + 1442695040888963407ull;
    return x;
}
__attribute__((noinline)) static uint64_t then(uint64_t x, int less) {
    for (int i = 0; i < 2000000 / less; i++) x = (x ^ x >> 27) * 0x94d049bb133111ebull;
    return x;
}
int main(int argc, char **argv) {
    int rounds = argc > 1 ? atoi(argv[1]) : 200, less = argc > 2 ? atoi(argv[2]) : 1;
    uint64_t x = 1, a = 0, b = 0;
    for (int i = 0; i < rounds; i++) {
        uint64_t t0 = used();
        x = first(x, less);
        uint64_t t1 = used();
        x = then(x, less);
        a += t1 - t0;
        b += used() - t1;
        usleep(less > 1 ? 4000 : 25000);
    }
    printf("%llu %llu %d\n", a, b, (int)(x & 1));
}
