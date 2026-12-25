/* Each of three workers keeps a tally of its own. Far from the others. */
#include <pthread.h>
#include <stdio.h>
#include <stdlib.h>
typedef struct { _Alignas(128) volatile long done; int id; } Worker;
static void *work(void *x) { Worker *w = x; for (int i = 0; i < 1500000; i++) w->done += w->id; return 0; }
int main(void) {
  pthread_t t[3];
  Worker *workers = aligned_alloc(128, 3 * sizeof(Worker));
  for (int i = 0; i < 3; i++) { workers[i].done = 0; workers[i].id = i + 1; pthread_create(&t[i], 0, work, &workers[i]); }
  long all = 0;
  for (int i = 0; i < 3; i++) { pthread_join(t[i], 0); all += workers[i].done; }
  printf("%ld\n", all);
}
