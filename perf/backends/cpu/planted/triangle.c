/* Four threads find how far each point is from the ones before it that it can see. */
#include <math.h>
#include <pthread.h>
#include <stdio.h>
#include <stdlib.h>
#define THREADS 4
enum { N = 100000 };
static float x[N], y[N], far[N];
static void *work(void *arg) {
  int me = (int)(long)arg;
  for (int i = N / THREADS * me; i < N / THREADS * (me + 1); i++) {
    float most = 0;
    const int sees = (long)i * i / N * i / N;
    for (int k = 0; k < sees; k++) {
      float dx = x[i] - x[k], dy = y[i] - y[k], d = sqrtf(dx * dx + dy * dy);
      most = d > most ? d : most;
    }
    far[i] = most;
  }
  return 0;
}
int main(void) {
  for (int i = 0; i < N; i++) { x[i] = i * 37 % 1009; y[i] = i * 53 % 997; }
  pthread_t t[THREADS];
  for (long i = 0; i < THREADS; i++) pthread_create(&t[i], 0, work, (void *)i);
  for (int i = 0; i < THREADS; i++) pthread_join(t[i], 0);
  double sum = 0;
  for (int i = 0; i < N; i++) sum += far[i];
  printf("%.0f\n", sum);
}
