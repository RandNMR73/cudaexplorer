/* Counts primes on four threads. */
#include <pthread.h>
#include <stdio.h>
#include <stdatomic.h>
static atomic_long next;
#define THREADS 4
#define MOST 24000000L
static long found[THREADS * 32];
static int prime(long c) {
  if (c < 2 || (c > 2 && c % 2 == 0)) return 0;
  for (unsigned d = 3; (long)d * d <= c; d += 2)
    if ((unsigned)c % d == 0) return 0;
  return 1;
}
static void *work(void *arg) {
  long me = (long)arg, from;
  while ((from = atomic_fetch_add(&next, 1000)) < MOST)
    for (long c = from; c < from + 1000; c++) found[me * 32] += prime(c);
  return 0;
}
int main(void) {
  pthread_t t[THREADS];
  long sum = 0;
  for (long i = 0; i < THREADS; i++) pthread_create(&t[i], 0, work, (void *)i);
  for (int i = 0; i < THREADS; i++) { pthread_join(t[i], 0); sum += found[i * 32]; }
  printf("%ld\n", sum);
}
