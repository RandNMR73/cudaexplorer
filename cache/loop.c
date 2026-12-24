/* loop.c: calls kernel(n, out) again and again and says for each call what it cost and which core it ran on. compare.py builds it together with a loop.
     loop N SECONDS MOST      until every core of the kind has MOST calls, or for SECONDS
   The first call builds the loop's data and the second fills the caches; neither is counted. A call that changed cores is thrown away. */
#include <pthread.h>
#include <pthread/qos.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <time.h>
#include <unistd.h>
extern int thread_selfcounts(uint32_t type, void *buf, size_t size);          /* xnu's sys/resource_private.h: instructions, cycles; P then E */
void kernel(size_t n, uint64_t *out);
static int core(void) { size_t c = 99; pthread_cpu_number_np(&c); return (int)c; }
int main(int c, char **v) {
  if (c < 4) return 2;
  pthread_set_qos_class_self_np(QOS_CLASS_USER_INTERACTIVE, 0);
  size_t n = strtoull(v[1], 0, 10); int most = atoi(v[3]), got[64] = {0};
  uint64_t out[64], end = clock_gettime_nsec_np(CLOCK_UPTIME_RAW) + strtoull(v[2], 0, 10) * 1000000000ull;
  setvbuf(stdout, 0, _IOLBF, 0);
  kernel(n, out);
  while (clock_gettime_nsec_np(CLOCK_UPTIME_RAW) < end) {
    int enough = 0;
    for (int i = 0; i < 64; i++) enough += got[i] >= most;
    if (enough >= 4) break;
    usleep(2000);                                                              /* a chance to wake up on another core */
    kernel(n, out);
    uint64_t a[4], b[4]; int at = core();
    thread_selfcounts(2, a, sizeof a);
    kernel(n, out);
    thread_selfcounts(2, b, sizeof b);
    if (core() != at || a[3] != b[3] || at < 0 || at > 63) continue;           /* moved, or on an efficiency core meanwhile */
    got[at]++;
    printf("{\"on_core\":%d,\"cycles\":%llu}\n", at, (unsigned long long)(b[1] - a[1]));
  }
  return 0;
}
