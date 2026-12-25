/* Four threads add up their own numbers, and keep a running total that a display could read at any time. */
#include <pthread.h>
#include <stdatomic.h>
#include <stdio.h>
#include <stdlib.h>
#define THREADS 4
enum { N = 4096, TIMES = 6000 };
typedef struct { atomic_long total; atomic_int seen; char rest[112]; } Progress;
static Progress progress[THREADS] __attribute__((aligned(128)));
static int numbers[THREADS][N];
static void *add(void *arg) {
  long me = (long)arg;
  Progress *p = &progress[me];
  for (int t = 0; t < TIMES; t++)
    for (int i = 0; i < N; i++) {
      atomic_fetch_add_explicit(&p->total, numbers[me][i], memory_order_relaxed);
      atomic_store_explicit(&p->seen, i, memory_order_relaxed);
    }
  return 0;
}
int main(void) {
  for (int m = 0; m < THREADS; m++) for (int i = 0; i < N; i++) numbers[m][i] = (i * 7 + m) % 100;
  pthread_t t[THREADS];
  for (long i = 0; i < THREADS; i++) pthread_create(&t[i], 0, add, (void *)i);
  long sum = 0;
  for (int i = 0; i < THREADS; i++) { pthread_join(t[i], 0); sum += progress[i].total; }
  printf("%ld\n", sum);
}
