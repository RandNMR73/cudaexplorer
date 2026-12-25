/* Four threads each fill their own bin, and take the bin's flag while they do, so that a reader could look at a whole one. */
#include <pthread.h>
#include <stdatomic.h>
#include <stdio.h>
#define THREADS 4
enum { TIMES = 6000000 };
typedef struct { _Alignas(128) atomic_flag taken; } Flag;
static Flag flags[THREADS];
static struct { _Alignas(128) long low, high; } bins[THREADS];
static void *fill(void *arg) {
  long me = (long)arg;
  unsigned s = 77 + me;
  for (int i = 0; i < TIMES; i++) {
    s = s * 1664525u + 1013904223u;
    while (atomic_flag_test_and_set_explicit(&flags[me].taken, memory_order_acquire)) {}
    if (s >> 31) bins[me].high += s & 15; else bins[me].low += s & 15;
    atomic_flag_clear_explicit(&flags[me].taken, memory_order_release);
  }
  return 0;
}
int main(void) {
  pthread_t t[THREADS];
  for (long i = 0; i < THREADS; i++) pthread_create(&t[i], 0, fill, (void *)i);
  long sum = 0;
  for (int i = 0; i < THREADS; i++) { pthread_join(t[i], 0); sum += bins[i].low - bins[i].high; }
  printf("%ld\n", sum);
}
