/* Four threads step a set of orbits. The later ones need more steps. */
#include <pthread.h>
#include <stdatomic.h>
#include <stdio.h>
#define THREADS 4
enum { ORBITS = 2000 };
static double ends[ORBITS];
static atomic_int next;
static void one(int k) {
  double x = 1, v = 0;
  for (long i = 0; i < (long)k * k / 12; i++) { v -= x * 0.001; x += v * 0.001; }
  ends[k] = x;
}
static void *work(void *arg) {
  const long me = (long)arg;
  for (int k = ORBITS / THREADS * me; k < ORBITS / THREADS * (me + 1); k++) one(k);
  return 0;
}
int main(void) {
  pthread_t t[THREADS];
  for (long i = 0; i < THREADS; i++) pthread_create(&t[i], 0, work, (void *)i);
  for (int i = 0; i < THREADS; i++) pthread_join(t[i], 0);
  double sum = 0;
  for (int i = 0; i < ORBITS; i++) sum += ends[i];
  printf("%.9f\n", sum + 0 * next);
}
