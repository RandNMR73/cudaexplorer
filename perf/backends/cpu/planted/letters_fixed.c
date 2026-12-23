/* Four threads count how often each of 4 symbols appears. The counts can be read while they work. */
#include <pthread.h>
#include <stdatomic.h>
#include <stdint.h>
#include <stdio.h>
#define THREADS 4
enum { N = 1 << 16, TIMES = 1000 };
static uint8_t text[THREADS][N];
static atomic_int seen[THREADS][4];
static void *work(void *arg) {
  long me = (long)arg;
  int mine[4] = {0};
  for (int t = 0; t < TIMES; t++)
    for (int i = 0; i < N; i++)
      mine[text[me][i] & 3]++;
  for (int k = 0; k < 4; k++) atomic_fetch_add(&seen[me][k], mine[k]);
  return 0;
}
int main(void) {
  uint32_t s = 2463534242u;
  for (int m = 0; m < THREADS; m++) for (int i = 0; i < N; i++) { s ^= s << 13; s ^= s >> 17; s ^= s << 5; text[m][i] = s >> 11; }
  pthread_t t[THREADS];
  for (long i = 0; i < THREADS; i++) pthread_create(&t[i], 0, work, (void *)i);
  for (int i = 0; i < THREADS; i++) pthread_join(t[i], 0);
  long total = 0;
  for (int m = 0; m < THREADS; m++) for (int k = 0; k < 4; k++) total += seen[m][k] * (long)k;
  printf("%ld\n", total);
}
