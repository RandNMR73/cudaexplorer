/* One thread hands numbers to another through a ring. */
#include <pthread.h>
#include <stdatomic.h>
#include <stdint.h>
#include <stdio.h>
enum { SIZE = 4096, COUNT = 12000000 };
static struct Ring { _Atomic uint32_t in; char gap[252]; _Atomic uint32_t out; } ring __attribute__((aligned(16384)));
static uint32_t box[SIZE] __attribute__((aligned(16384)));
static void *send(void *arg) {
  uint32_t x = 5, out = 0;
  for (uint32_t i = 0; i < COUNT; i++) {
    while (i - out == SIZE) out = atomic_load_explicit(&ring.out, memory_order_acquire);
    x = x * 1664525u + 1013904223u;
    box[i % SIZE] = x;
    if (i % 64 == 63) atomic_store_explicit(&ring.in, i + 1, memory_order_release);
  }
  return arg;
}
int main(void) {
  pthread_t t;
  pthread_create(&t, 0, send, 0);
  uint64_t sum = 0;
  uint32_t in = 0;
  for (uint32_t i = 0; i < COUNT; i++) {
    while (in == i) in = atomic_load_explicit(&ring.in, memory_order_acquire);
    sum = sum * 3 + box[i % SIZE];
    if (i % 64 == 63) atomic_store_explicit(&ring.out, i + 1, memory_order_release);
  }
  pthread_join(t, 0);
  printf("%llu\n", (unsigned long long)sum);
}
