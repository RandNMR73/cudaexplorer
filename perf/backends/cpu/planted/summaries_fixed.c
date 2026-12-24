/* Four threads each sum up their own numbers: how many are odd, the total and the largest. */
#include <pthread.h>
#include <stdio.h>
#define THREADS 4
enum { N = 4096, TIMES = 5000 };
typedef struct { long odd, total, largest, seen; } Summary;
static Summary results[THREADS] __attribute__((aligned(128)));
static long numbers[THREADS][N] __attribute__((aligned(16384)));
__attribute__((noinline)) static void sum_up(const long *x, long n, Summary *out) {
  Summary s = *out;
  for (long i = 0; i < n; i++) {
    s.odd += x[i] & 1;
    s.total += x[i];
    s.seen++;
    if (x[i] > s.largest) s.largest = x[i];
  }
  *out = s;
}
static void *work(void *arg) {
  const long me = (long)arg;
  for (int t = 0; t < TIMES; t++) sum_up(numbers[me], N, &results[me]);
  return 0;
}
int main(void) {
  for (int m = 0; m < THREADS; m++) for (long i = 0; i < N; i++) numbers[m][i] = i * 7919 % 1000 + m;
  pthread_t t[THREADS];
  for (long i = 0; i < THREADS; i++) pthread_create(&t[i], 0, work, (void *)i);
  for (int i = 0; i < THREADS; i++) pthread_join(t[i], 0);
  long all = 0;
  for (int i = 0; i < THREADS; i++) all += results[i].odd + results[i].total + results[i].largest + results[i].seen;
  printf("%ld\n", all);
}
