/* Four threads each shade their own part of a picture. */
#include <pthread.h>
#include <stdio.h>
#define THREADS 4
enum { N = 1 << 14, TIMES = 160000 };
static float part[THREADS][N] __attribute__((aligned(16384)));
static void *work(void *arg) {
  float *p = part[(long)arg];
  for (int t = 0; t < TIMES; t++)
    for (int i = 0; i < N; i++) {
      float v = p[i];
      p[i] = (v * 0.5f + 0.25f) * (v * 0.125f + 0.75f) + (v * 0.25f - 0.5f) * 0.5f;
    }
  return 0;
}
int main(void) {
  pthread_t t[THREADS];
  for (long i = 0; i < THREADS; i++) pthread_create(&t[i], 0, work, (void *)i);
  for (int i = 0; i < THREADS; i++) pthread_join(t[i], 0);
  printf("%.3f\n", part[0][5] + part[3][9]);
}
