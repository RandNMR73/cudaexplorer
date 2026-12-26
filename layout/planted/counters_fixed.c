/* One thread counts what it found, the other what it missed. Each count has a line of its own. */
#include <pthread.h>
#include <stdatomic.h>
#include <stdio.h>
enum { TIMES = 2000000 };
static struct { _Alignas(128) atomic_long found; _Alignas(128) atomic_long missed; } stats;
static void *finder(void *x) { for (int i = 0; i < TIMES; i++) atomic_fetch_add_explicit(&stats.found, 1, memory_order_relaxed); return 0; }
static void *misser(void *x) { for (int i = 0; i < TIMES; i++) atomic_fetch_add_explicit(&stats.missed, 1, memory_order_relaxed); return 0; }
int main(void) {
  pthread_t a, b;
  pthread_create(&a, 0, finder, 0); pthread_create(&b, 0, misser, 0);
  pthread_join(a, 0); pthread_join(b, 0);
  printf("%ld %ld\n", stats.found, stats.missed);
}
