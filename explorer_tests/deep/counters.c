/* Two threads, each adding to a counter of its own. `gap` numbers lie between the counters: at 1 they share a line, at 16 they don't, and at 0
   they are one counter. The first thread clears them before and adds them up after, while nobody else runs: that is no clash. */
#include <pthread.h>
#include <stddef.h>
#include <stdint.h>
//@ n = 1000
//@ gap = 1
//@ y = 64
typedef struct { uint64_t *at; size_t n; } Job;
static void *work(void *v) {
  Job *j = (Job *)v;
  for (size_t i = 0; i < j->n; i++) ++*(volatile uint64_t *)j->at;
  return 0;
}
void kernel(size_t n, int gap, uint64_t *y) {
  pthread_t t[2];
  Job job[2];
  y[0] = y[gap] = 0;
  for (int i = 0; i < 2; i++) { job[i].at = y + i * gap; job[i].n = n; pthread_create(&t[i], 0, work, &job[i]); }
  for (int i = 0; i < 2; i++) pthread_join(t[i], 0);
  y[32] = y[0] + y[gap];
}
