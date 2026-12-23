/* Each of four threads keeps the highest value it has seen, where others may look at it. */
#include <pthread.h>
#include <stdatomic.h>
#include <stdint.h>
#include <stdio.h>
#define THREADS 4
enum { TIMES = 12000000, APART = 32 };
static _Atomic uint32_t peak[THREADS * APART] __attribute__((aligned(128)));
static void *work(void *arg) {
  long me = (long)arg;
  uint32_t s = 77 + me;
  for (int i = 0; i < TIMES; i++) {
    s = s * 1664525u + 1013904223u;
    uint32_t was = atomic_load_explicit(&peak[me * APART], memory_order_relaxed), now = (was >> 1) + (s >> 2);
    atomic_compare_exchange_strong(&peak[me * APART], &was, now);
  }
  return 0;
}
int main(void) {
  pthread_t t[THREADS];
  for (long i = 0; i < THREADS; i++) pthread_create(&t[i], 0, work, (void *)i);
  for (int i = 0; i < THREADS; i++) pthread_join(t[i], 0);
  uint32_t all = 0;
  for (int i = 0; i < THREADS; i++) all ^= peak[i * APART];
  printf("%u\n", all);
}
