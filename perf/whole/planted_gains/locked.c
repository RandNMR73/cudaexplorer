// Three threads. Each item takes as long outside the lock as inside it, so a plain profile gives both lines the same time. Only the one inside holds the others up.
#include "work.h"
#ifndef FASTER_alone
#define FASTER_alone 0
#endif
#ifndef FASTER_inside
#define FASTER_inside 0
#endif
enum { THREADS = 3, ITEMS = 400 };
static pthread_mutex_t lock = PTHREAD_MUTEX_INITIALIZER;
static uint64_t shared;

__attribute__((noinline)) static uint64_t alone(uint64_t x) {
    CHAIN(x, STEPS(500, FASTER_alone));                 // LINE alone
    return x;
}
__attribute__((noinline)) static void inside(uint64_t x) {
    CHAIN(x, STEPS(500, FASTER_inside));                // LINE inside
    shared += x;
}
static void *worker(void *p) {
    fast_core();
    for (int i = 0; i < ITEMS; i++) {
        uint64_t x = alone(i);
        pthread_mutex_lock(&lock);
        inside(x);
        pthread_mutex_unlock(&lock);
    }
    return p;
}
int main(void) {
    pthread_t t[THREADS];
    fast_core();
    for (int i = 0; i < THREADS; i++) pthread_create(&t[i], 0, worker, 0);
    for (int i = 0; i < THREADS; i++) pthread_join(t[i], 0);
    printf("%llu\n", (unsigned long long)shared);
}
