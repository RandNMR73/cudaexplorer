/* Four threads take numbered jobs from one counter, and add up something small for each. */
#include <pthread.h>
#include <stdio.h>
#define THREADS 4
enum { JOBS = 12000000, TAKE = 1000 };
static pthread_mutex_t door = PTHREAD_MUTEX_INITIALIZER;
static int next_job;
static long sums[THREADS][16];
static void *work(void *arg) {
  long me = (long)arg, sum = 0;
  for (;;) {
    pthread_mutex_lock(&door);
    const int from = next_job;
    next_job += TAKE;
    pthread_mutex_unlock(&door);
    if (from >= JOBS) break;
    for (int j = from; j < from + TAKE; j++) sum += (long)j * j % 7;
  }
  sums[me][0] = sum;
  return 0;
}
int main(void) {
  pthread_t t[THREADS];
  for (long i = 0; i < THREADS; i++) pthread_create(&t[i], 0, work, (void *)i);
  for (int i = 0; i < THREADS; i++) pthread_join(t[i], 0);
  printf("%ld\n", sums[0][0] + sums[1][0] + sums[2][0] + sums[3][0]);
}
