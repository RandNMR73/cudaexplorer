/* Estimates pi by throwing darts on four threads. */
#include <pthread.h>
#include <stdatomic.h>
#include <stdint.h>
#include <stdio.h>
#define THREADS 4
#define EACH 15000000
static atomic_long hits;
static void *work(void *arg) {
  uint64_t s = 88172645463325252ull + (uint64_t)arg * 977;
  long mine = 0;
  for (int i = 0; i < EACH; i++) {
    s ^= s << 13; s ^= s >> 7; s ^= s << 17;
    double x = (uint32_t)s * 0x1p-32, y = (uint32_t)(s >> 32) * 0x1p-32;
    long inside = x * x + y * y < 1;
    mine += inside;
  }
  atomic_fetch_add(&hits, mine);
  return 0;
}
int main(void) {
  pthread_t t[THREADS];
  for (long i = 0; i < THREADS; i++) pthread_create(&t[i], 0, work, (void *)i);
  for (int i = 0; i < THREADS; i++) pthread_join(t[i], 0);
  printf("%.6f\n", 4.0 * hits / THREADS / EACH);
}
