/* Four threads age a small table, each its own cells, again and again. */
#include <pthread.h>
#include <stdio.h>
#define THREADS 4
enum { CELLS = 2048, TIMES = 200000 };
static int table[CELLS] __attribute__((aligned(16384)));
static void *work(void *arg) {
  const int me = (int)(long)arg;
  for (int t = 0; t < TIMES; t++) {
    for (int i = 0; i < CELLS / THREADS; i++) {
      const int cell = i + CELLS / THREADS * me;
      table[cell] = table[cell] * 5 + me;
    }
    __asm__ volatile("" : : : "memory");
  }
  return 0;
}
int main(void) {
  for (int i = 0; i < CELLS; i++) table[i] = i;
  pthread_t t[THREADS];
  for (long i = 0; i < THREADS; i++) pthread_create(&t[i], 0, work, (void *)i);
  for (int i = 0; i < THREADS; i++) pthread_join(t[i], 0);
  unsigned sum = 0;
  for (int i = 0; i < CELLS; i++) sum += (unsigned)table[i];
  printf("%u\n", sum);
}
