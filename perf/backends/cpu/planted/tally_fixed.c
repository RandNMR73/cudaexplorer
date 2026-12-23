/* Four threads each count the odd and even numbers they make. Another part of the program may read the counts. */
#include <pthread.h>
#include <stdatomic.h>
#include <stdio.h>
#define THREADS 4
#define EACH 12000000L
static struct { atomic_long odd, even; char apart[128 - 2 * sizeof(long)]; } count[THREADS];
static void *work(void *arg) {
  long me = (long)arg;
  unsigned s = 12345 + me;
  for (long i = 0; i < EACH; i++) {
    s = s * 1664525u + 1013904223u;
    atomic_fetch_add_explicit(s >> 31 ? &count[me].odd : &count[me].even, 1, memory_order_relaxed);
  }
  return 0;
}
int main(void) {
  pthread_t t[THREADS];
  for (long i = 0; i < THREADS; i++) pthread_create(&t[i], 0, work, (void *)i);
  long odd = 0, even = 0;
  for (int i = 0; i < THREADS; i++) { pthread_join(t[i], 0); odd += count[i].odd; even += count[i].even; }
  printf("%ld %ld\n", odd, even);
}
