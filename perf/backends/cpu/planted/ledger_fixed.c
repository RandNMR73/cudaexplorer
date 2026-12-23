/* Four threads add up a long list of amounts. */
#include <pthread.h>
#include <stdio.h>
#define THREADS 4
#define EACH 8000000
static pthread_mutex_t lock = PTHREAD_MUTEX_INITIALIZER;
static double total;
static void *work(void *arg) {
  long me = (long)arg;
  double mine = 0;
  for (int i = 0; i < EACH; i++) {
    double v = (i * 7 + me) % 1000;
    for (int k = 0; k < 6; k++) v = v * 0.99 + 1;
    mine += v;
  }
  pthread_mutex_lock(&lock);
  total += mine;
  pthread_mutex_unlock(&lock);
  return 0;
}
int main(void) {
  pthread_t t[THREADS];
  for (long i = 0; i < THREADS; i++) pthread_create(&t[i], 0, work, (void *)i);
  for (int i = 0; i < THREADS; i++) pthread_join(t[i], 0);
  printf("%.0f\n", total);
}
