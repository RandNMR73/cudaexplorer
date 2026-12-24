// One thread and three lines. Here the time spent is the time to gain, so causal profiling must give the plain profile's answer.
#include "work.h"
#ifndef FASTER_first
#define FASTER_first 0
#endif
#ifndef FASTER_second
#define FASTER_second 0
#endif
__attribute__((noinline)) static uint64_t first(uint64_t x) {
    CHAIN(x, STEPS(500, FASTER_first));                 // LINE first
    return x;
}
__attribute__((noinline)) static uint64_t second(uint64_t x) {
    CHAIN(x, STEPS(300, FASTER_second));                // LINE second
    return x;
}
__attribute__((noinline)) static uint64_t third(uint64_t x) {
    CHAIN(x, STEPS(200, 0));                            // LINE third
    return x;
}
int main(void) {
    uint64_t x = 1;
    fast_core();
    for (int i = 0; i < 800; i++) x = third(second(first(x)));
    printf("%llu\n", (unsigned long long)x);
}
