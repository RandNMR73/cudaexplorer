// THREADS threads that never stop to wait compute for 1.5 s of clock time, so whatever a thread's own clock doesn't count it stood in line for a core. ./line THREADS FILE
// It adds a line to FILE: the seconds all threads together stood in line, and the seconds they computed.
#include <pthread.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <time.h>

static double line[256], ran[256];
static volatile uint64_t sink;
static void *work(void *arg) {
    long me = (long)arg;
    uint64_t w0 = clock_gettime_nsec_np(CLOCK_UPTIME_RAW), c0 = clock_gettime_nsec_np(CLOCK_THREAD_CPUTIME_ID), w, x = me + 1;
    do {
        for (int i = 0; i < 100000; i++) x = x * 6364136223846793005ull + 1442695040888963407ull;
        w = clock_gettime_nsec_np(CLOCK_UPTIME_RAW);
    } while (w - w0 < 1500000000ull);
    ran[me] = (clock_gettime_nsec_np(CLOCK_THREAD_CPUTIME_ID) - c0) * 1e-9;
    line[me] = (w - w0) * 1e-9 - ran[me];
    sink = x;
    return 0;
}
int main(int argc, char **argv) {
    int n = atoi(argv[1]);
    pthread_t t[256];
    for (long i = 1; i < n; i++) pthread_create(&t[i], 0, work, (void *)i);
    work(0);
    for (int i = 1; i < n; i++) pthread_join(t[i], 0);
    double l = 0, r = 0;
    for (int i = 0; i < n; i++) l += line[i], r += ran[i];
    FILE *f = fopen(argv[2], "a");
    fprintf(f, "%f %f\n", l, r);
    fclose(f);
}
