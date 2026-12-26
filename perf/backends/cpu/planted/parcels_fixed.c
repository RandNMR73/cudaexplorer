/* Four threads weigh parcels. The total of each district is kept under one lock. */
#include <pthread.h>
#include <stdint.h>
#include <stdio.h>
#define THREADS 4
enum { PARCELS = 500000, DISTRICTS = 16 };
static pthread_mutex_t door = PTHREAD_MUTEX_INITIALIZER;
static uint64_t total[DISTRICTS];
static void *work(void *arg) {
  uint32_t x = 3u + (uint32_t)(long)arg;
  uint64_t mine[DISTRICTS] = {0};
  for (int i = 0; i < PARCELS; i++) {
    x = x * 1664525u + 1013904223u;
    mine[x >> 28] += x >> 8 & 1023;
  }
  pthread_mutex_lock(&door);
  for (int i = 0; i < DISTRICTS; i++) total[i] += mine[i];
  pthread_mutex_unlock(&door);
  return 0;
}
int main(void) {
  pthread_t t[THREADS];
  for (long i = 0; i < THREADS; i++) pthread_create(&t[i], 0, work, (void *)i);
  for (int i = 0; i < THREADS; i++) pthread_join(t[i], 0);
  uint64_t sum = 0;
  for (int i = 0; i < DISTRICTS; i++) sum = sum * 31 + total[i];
  printf("%llu\n", (unsigned long long)sum);
}
