/* Four runners. Each looks at how far the others are after every 256 steps. */
#include <pthread.h>
#include <stdatomic.h>
#include <stdint.h>
#include <stdio.h>
#define THREADS 4
enum { STEPS = 4000000 };
static _Atomic uint32_t place[THREADS] __attribute__((aligned(16384)));
static _Atomic uint32_t led;
static uint64_t sums[THREADS][16];
static void *work(void *arg) {
  const int me = (int)(long)arg;
  uint32_t x = 7u + (uint32_t)me, ahead = 0;
  uint64_t sum = 0;
  for (int i = 0; i < STEPS; i++) {
    x = x * 1664525u + 1013904223u;
    sum += x >> 28;
    if (i % 256 != 255) continue;
    atomic_store_explicit(&place[me], (uint32_t)sum, memory_order_relaxed);
    for (int k = 0; k < THREADS; k++) ahead += atomic_load_explicit(&place[k], memory_order_relaxed) < (uint32_t)sum;
  }
  atomic_fetch_add(&led, ahead);
  sums[me][0] = sum;
  return 0;
}
int main(void) {
  pthread_t t[THREADS];
  for (long i = 0; i < THREADS; i++) pthread_create(&t[i], 0, work, (void *)i);
  for (int i = 0; i < THREADS; i++) pthread_join(t[i], 0);
  printf("%llu\n", (unsigned long long)(sums[0][0] + sums[1][0] + sums[2][0] + sums[3][0]));
}
