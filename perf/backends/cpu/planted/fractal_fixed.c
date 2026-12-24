/* Draws part of the Mandelbrot set on four threads. */
#include <pthread.h>
#include <stdatomic.h>
#include <stdio.h>
#define THREADS 4
enum { WIDE = 1200, HIGH = 1200, DEEP = 1500 };
static int shade[HIGH][WIDE];
static atomic_int next;
static void row(int y) {
  for (int x = 0; x < WIDE; x++) {
    double cr = -1.6 + 2.0 * x / WIDE, ci = -3.0 + 3.2 * y / HIGH, r = 0, i = 0;
    int n = 0;
    while (n < DEEP && r * r + i * i < 4) { double t = r * r - i * i + cr; i = 2 * r * i + ci; r = t; n++; }
    shade[y][x] = n;
  }
}
static void *work(void *arg) {
  int y;
  (void)arg;
  while ((y = atomic_fetch_add(&next, 1)) < HIGH) row(y);
  return 0;
}
int main(void) {
  pthread_t t[THREADS];
  for (long i = 0; i < THREADS; i++) pthread_create(&t[i], 0, work, (void *)i);
  for (int i = 0; i < THREADS; i++) pthread_join(t[i], 0);
  long sum = 0;
  for (int y = 0; y < HIGH; y++) for (int x = 0; x < WIDE; x++) sum += shade[y][x];
  printf("%ld\n", sum);
}
