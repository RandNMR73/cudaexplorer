// The main thread waits in a join from the first moment to the last; two threads do the work.
#include <pthread.h>
#include <stdio.h>
#include <time.h>
static double now(void) { struct timespec t; clock_gettime(CLOCK_MONOTONIC, &t); return t.tv_sec + t.tv_nsec * 1e-9; }
static volatile double sink;
__attribute__((noinline)) static double heavy(double x) {
    for (int i = 0; i < 200000; i++)
        x = x * 1.0000001 + 1e-9;
    return x;
}
static void *work(void *end) {
    double x = 1;
    while (now() < *(double *)end) x = heavy(x) > 1e6 ? 1 : x + 1e-6;
    sink = x;
    return 0;
}
int main(void) {
    double end = now() + 5;
    pthread_t t[2];
    for (int i = 0; i < 2; i++) pthread_create(&t[i], 0, work, &end);
    for (int i = 0; i < 2; i++) pthread_join(t[i], 0);
    puts("done");
    return 0;
}
