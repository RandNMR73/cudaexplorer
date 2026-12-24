// Scores a table of readings on several threads and prints how many fall in each band: ./tally [SEED]
#include <pthread.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>

enum { READINGS = 12000000, THREADS = 4, BANDS = 16 };

static uint32_t readings[READINGS];
static long bands[BANDS];
static uint64_t sum;
static pthread_mutex_t guard = PTHREAD_MUTEX_INITIALIZER;

static uint32_t next(uint32_t *state) {
    *state ^= *state << 13;
    *state ^= *state >> 17;
    *state ^= *state << 5;
    return *state;
}

static uint32_t score(uint32_t x) {
    for (int i = 0; i < 6; i++) {
        x = (x ^ (x >> 15)) * 0x2c1b3c6du;
        x = (x ^ (x >> 12)) * 0x297a2d39u;
    }
    return x ^ (x >> 15);
}

static void note(uint32_t s) {
    pthread_mutex_lock(&guard);
    bands[s % BANDS]++;
    sum += s;
    pthread_mutex_unlock(&guard);
}

static void *work(void *arg) {
    long part = (long)arg;
    for (long i = part; i < READINGS; i += THREADS)
        note(score(readings[i]));
    return NULL;
}

int main(int argc, char **argv) {
    uint32_t state = 2463534242u + (argc > 1 ? (uint32_t)atoi(argv[1]) : 1);
    for (long i = 0; i < READINGS; i++)
        readings[i] = next(&state);
    pthread_t threads[THREADS];
    for (long t = 0; t < THREADS; t++)
        pthread_create(&threads[t], NULL, work, (void *)t);
    for (long t = 0; t < THREADS; t++)
        pthread_join(threads[t], NULL);
    for (int b = 0; b < BANDS; b++)
        printf("band %d: %ld\n", b, bands[b]);
    printf("sum %llu\n", (unsigned long long)sum);
    return 0;
}
