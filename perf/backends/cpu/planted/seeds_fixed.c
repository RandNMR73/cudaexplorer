/* Four threads throw dice. Each has its own seed. */
#include <pthread.h>
#include <stdint.h>
#include <stdio.h>
#define THREADS 4
enum { THROWS = 15000000 };
static uint32_t seeds[THREADS] __attribute__((aligned(128))) = {11, 22, 33, 44};
static long sums[THREADS][16];
__attribute__((noinline)) static uint32_t throw_dice(uint32_t *seed) {
  *seed = *seed * 1664525u + 1013904223u;
  return (*seed >> 16) % 6 + 1;
}
static void *work(void *arg) {
  const long me = (long)arg;
  long sum = 0;
  uint32_t mine = seeds[me];
  for (int i = 0; i < THROWS; i++) sum += throw_dice(&mine);
  seeds[me] = mine;
  sums[me][0] = sum;
  return 0;
}
int main(void) {
  pthread_t t[THREADS];
  for (long i = 0; i < THREADS; i++) pthread_create(&t[i], 0, work, (void *)i);
  for (int i = 0; i < THREADS; i++) pthread_join(t[i], 0);
  printf("%ld\n", sums[0][0] + sums[1][0] + sums[2][0] + sums[3][0]);
}
