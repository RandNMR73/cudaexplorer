/* bandwidth.c: how much several cores of one kind move at once.   bandwidth P|E read|write|copy THREADS BYTES MILLISECONDS SAMPLES
   Each thread has BYTES of its own and goes through them in order, 128 bytes at a time in 16-byte registers. A copy reads one half and writes the other.
   One line of JSON for each sample: for each thread what it moved, in how many of its own cycles and nanoseconds, and the core it began and ended on.
   macOS can't be told which core to use, only how urgent a thread is, and it counts a thread's cycles on each kind apart: "strayed" are those on the other kind. */
#include <pthread.h>
#include <stdatomic.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mman.h>
#include <time.h>
#include <unistd.h>
typedef uint64_t u64;
extern int thread_selfcounts(uint32_t type, void *buf, size_t size);      /* xnu's sys/resource_private.h: instructions, cycles; P then E */
typedef struct { char *m; u64 moved, ns, cycles, strayed; size_t from, to; } One;
static int efficiency, what; static u64 bytes;
static _Atomic int ready, go, stop;
static u64 now(void) { return clock_gettime_nsec_np(CLOCK_UPTIME_RAW); }
static void once(char *m) {
  char *p = m, *e = m + (what == 2 ? bytes / 2 : bytes);
  const u64 far = bytes / 2;
  if (what == 0) for (; p < e; p += 128) __asm__ volatile("ldp q0, q1, [%0]\nldp q2, q3, [%0, #32]\nldp q4, q5, [%0, #64]\nldp q6, q7, [%0, #96]" :: "r"(p) : "v0", "v1", "v2", "v3", "v4", "v5", "v6", "v7", "memory");
  else if (what == 1) for (; p < e; p += 128) __asm__ volatile("stp q0, q1, [%0]\nstp q0, q1, [%0, #32]\nstp q0, q1, [%0, #64]\nstp q0, q1, [%0, #96]" :: "r"(p) : "memory");
  else for (; p < e; p += 128) __asm__ volatile("ldp q0, q1, [%0]\nldp q2, q3, [%0, #32]\nldp q4, q5, [%0, #64]\nldp q6, q7, [%0, #96]\n"
                                                 "stp q0, q1, [%1]\nstp q2, q3, [%1, #32]\nstp q4, q5, [%1, #64]\nstp q6, q7, [%1, #96]" :: "r"(p), "r"(p + far) : "v0", "v1", "v2", "v3", "v4", "v5", "v6", "v7", "memory");
}
static void *work(void *x) {
  One *o = x; const int m = efficiency ? 2 : 0, other = 2 - m;
  pthread_set_qos_class_self_np(efficiency ? QOS_CLASS_BACKGROUND : QOS_CLASS_USER_INTERACTIVE, 0);
  o->m = mmap(0, bytes, PROT_READ | PROT_WRITE, MAP_ANON | MAP_PRIVATE, -1, 0);
  if (o->m == MAP_FAILED) exit(3);
  memset(o->m, 1, bytes);
  const int many = bytes < 1 << 20 ? (int)((1 << 20) / bytes) : 1;                       /* passes between two looks at the clock */
  atomic_fetch_add(&ready, 1);
  while (!atomic_load_explicit(&go, memory_order_acquire)) {}
  for (int i = 0; i < many; i++) once(o->m);
  u64 a[4], b[4], t = now(), n = 0;
  pthread_cpu_number_np(&o->from);
  thread_selfcounts(2, a, sizeof a);
  do { for (int i = 0; i < many; i++) once(o->m); n += many * bytes; } while (!atomic_load_explicit(&stop, memory_order_relaxed));
  thread_selfcounts(2, b, sizeof b);
  o->ns = now() - t; pthread_cpu_number_np(&o->to);
  o->moved = n; o->cycles = b[m + 1] - a[m + 1]; o->strayed = b[other + 1] - a[other + 1];
  munmap(o->m, bytes);
  return 0;
}
int main(int c, char **v) {
  if (c != 7) return 2;
  efficiency = v[1][0] == 'E'; what = v[2][0] == 'r' ? 0 : v[2][0] == 'w' ? 1 : 2; bytes = strtoull(v[4], 0, 10);
  const int threads = atoi(v[3]), ms = atoi(v[5]), samples = atoi(v[6]);
  if (threads < 1 || threads > 16 || bytes < 512 || bytes % 256) return 2;
  for (int s = 0; s < samples; s++) {
    One o[16] = {0}; pthread_t th[16];
    atomic_store(&ready, 0); atomic_store(&go, 0); atomic_store(&stop, 0);
    for (int i = 0; i < threads; i++) pthread_create(&th[i], 0, work, &o[i]);
    while (atomic_load(&ready) < threads) usleep(200);
    atomic_store_explicit(&go, 1, memory_order_release);
    usleep(ms * 1000);                                                                     /* this thread sleeps, so it takes no core */
    atomic_store(&stop, 1);
    for (int i = 0; i < threads; i++) pthread_join(th[i], 0);
    printf("{\"core\":\"%c\",\"what\":\"%s\",\"threads\":%d,\"bytes\":%llu,\"each\":[", v[1][0], v[2], threads, bytes);
    for (int i = 0; i < threads; i++) printf("%s[%llu,%llu,%llu,%llu,%zu,%zu]", i ? "," : "", o[i].moved, o[i].ns, o[i].cycles, o[i].strayed, o[i].from, o[i].to);
    printf("]}\n"); fflush(stdout);
  }
  return 0;
}
