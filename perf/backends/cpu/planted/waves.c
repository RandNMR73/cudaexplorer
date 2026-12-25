/* Four threads shape their own waves with a polynomial. */
#include <pthread.h>
#include <stdio.h>
#define THREADS 4
enum { N = 4096, TIMES = 160000 };
static float wave[THREADS][N] __attribute__((aligned(16384)));
static void *work(void *arg) {
  float *w = wave[(long)arg];
  for (int t = 0; t < TIMES; t++)
    for (int i = 0; i < N; i++) {
      const float x = w[i], y = x * x;
      w[i] = x * (0.999f + y * (-0.1666f + y * (0.00833f - y * 0.000198f))) + 0.01f;
    }
  return 0;
}
int main(void) {
  for (int m = 0; m < THREADS; m++) for (int i = 0; i < N; i++) wave[m][i] = (float)i / N;
  pthread_t t[THREADS];
  for (long i = 0; i < THREADS; i++) pthread_create(&t[i], 0, work, (void *)i);
  for (int i = 0; i < THREADS; i++) pthread_join(t[i], 0);
  double sum = 0;
  for (int m = 0; m < THREADS; m++) for (int i = 0; i < N; i++) sum += wave[m][i];
  printf("%.4f\n", sum);
}
