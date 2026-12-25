/* call.c: calls one function over and over with made-up data. source.py writes perf_adapter.h's other half: perf_call and perf_buffers.
   Modes: reach (how far into each buffer it goes, for several sizes), time (samples), count (run for a while under the recorder). */
#include <math.h>
#include <pthread.h>
#include <signal.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mman.h>
#include <sys/wait.h>
#include <time.h>
#include <unistd.h>
#include <mach-o/dyld.h>
typedef uint64_t u64;
extern int thread_selfcounts(uint32_t type, void *buf, size_t size);
extern void perf_call(void **, const double *, const size_t *);
extern void *perf_address(void);
extern const char perf_kinds[];               /* one letter a buffer: f float, d double, i whole number, c text; capitals are written to */
extern const int perf_sizes[], perf_buffers, perf_scalars;
extern const int perf_fields[][5];            /* s: an array of structs. Which buffer, then the place, kind, size and count of the numbers in each */
#define ROOM (1ull << 30)
#define UNDER (64ull << 20)
static char *buf[32], *kept[32]; static size_t len[32]; static double num[32]; static size_t range_;
static u64 now(void) { return clock_gettime_nsec_np(CLOCK_UPTIME_RAW); }
static void perf_fill(int i, size_t n) {
  uint32_t s = (uint32_t)(i + 1) * 2654435761u + 1; const int z = perf_sizes[i]; const char k = perf_kinds[i] | 32;
  u64 top = range_ ? range_ : 1;
  if (k == 's') {
    for (size_t j = 0; j < n; j++) for (int f = 0; perf_fields[f][0] >= 0; f++) if (perf_fields[f][0] == i) for (int q = 0; q < perf_fields[f][4]; q++) {
      const int w = perf_fields[f][3], c = perf_fields[f][2] | 32; char *at = buf[i] + j * z + perf_fields[f][1] + q * w;
      s ^= s << 13; s ^= s >> 17; s ^= s << 5;
      if (c == 'f') { float v = 0.5f + (float)(s >> 9) / 8388608.0f; memcpy(at, &v, 4); }
      else if (c == 'd') { double v = 0.5 + (double)(s >> 9) / 8388608.0; memcpy(at, &v, 8); }
      else if (c == 'c') *at = q + 1 < perf_fields[f][4] ? 'a' + s % 26 : 0;
      else { u64 v = w == 1 ? s % 2 : w == 2 ? s % (top < 32767 ? top : 32767) : s % top; memcpy(at, &v, w); }
    }
    return;
  }
  for (size_t j = 0; j < n; j++) {
    s ^= s << 13; s ^= s >> 17; s ^= s << 5;
    if (k == 'f') ((float *)buf[i])[j] = 0.5f + (float)(s >> 9) / 8388608.0f;
    else if (k == 'd') ((double *)buf[i])[j] = 0.5 + (double)(s >> 9) / 8388608.0;
    else if (k == 'c') buf[i][j] = 'a' + s % 26;
    else { u64 v = z == 1 ? s >> 24 : z == 2 ? s % (top < 32767 ? top : 32767) : s % top; memcpy(buf[i] + j * z, &v, z); }
  }
  if (k == 'c' && n) buf[i][n < top ? n - 1 : top] = 0;
}
static void perf_make(void) {
  for (int i = 0; i < perf_buffers; i++) if (!buf[i]) {
    char *m = mmap(0, ROOM, PROT_READ | PROT_WRITE, MAP_ANON | MAP_PRIVATE | MAP_NORESERVE, -1, 0);
    if (m == MAP_FAILED) { fprintf(stderr, "no room\n"); exit(65); }
    buf[i] = m + UNDER + 256 * i;                       /* apart, so two buffers never share a page offset */
  }
}
static void perf_restore(void) { for (int i = 0; i < perf_buffers; i++) if (kept[i]) memcpy(buf[i], kept[i], len[i] * perf_sizes[i]); }
typedef struct { const char *mode; double ms; int samples; } Job;
static void *perf_run(void *v) {
  Job *j = v; u64 tid, a[4], b[4], calls = 1, t;
  pthread_threadid_np(0, &tid);
  pthread_set_qos_class_self_np(QOS_CLASS_USER_INTERACTIVE, 0);
  void *p[33]; for (int i = 0; i < perf_buffers; i++) p[i] = buf[i];
  perf_call(p, num, len);
  for (;;) { perf_restore(); t = now(); for (u64 c = 0; c < calls; c++) perf_call(p, num, len); t = now() - t; if (t > 500000 || calls > 1u << 24) break; calls *= 2; }
  if (!strcmp(j->mode, "time")) {
    for (int s = 0; s < j->samples; s++) {
      perf_restore(); perf_call(p, num, len);
      thread_selfcounts(2, a, sizeof a); t = now();
      for (u64 c = 0; c < calls; c++) perf_call(p, num, len);
      t = now() - t; thread_selfcounts(2, b, sizeof b);
      printf("@perf sample %llu %llu %llu %llu %llu %llu\n", calls, t, b[0] - a[0], b[1] - a[1], b[2] - a[2], b[3] - a[3]);
    }
    return 0;
  }
  u64 until = now() + (u64)(j->ms * 1e6), n = 0;
  thread_selfcounts(2, a, sizeof a);
  while (now() < until) { perf_restore(); for (u64 c = 0; c < calls; c++) perf_call(p, num, len); n += calls; }
  thread_selfcounts(2, b, sizeof b);
  printf("@perf phase %llu %llu %llu %llu %llu %llu\n", tid, n, b[0] - a[0], b[1] - a[1], b[2] - a[2], b[3] - a[3]);
  return 0;
}
#ifdef PROBE
extern char *probe_lo[32], *probe_hi[32]; extern u64 probe_reach[32], probe_under[32], probe_accesses; extern int probe_n; extern void probe_report(void), probe_again(void);
#endif
/* call MODE MS SAMPLES RANGE LEN... NUMBER... */
int main(int argc, char **argv) {
  if (argc != 5 + perf_buffers + perf_scalars) { fprintf(stderr, "bad arguments\n"); return 64; }
  Job j = {argv[1], atof(argv[2]), atoi(argv[3])}; range_ = strtoull(argv[4], 0, 10);
  perf_make();
  for (int i = 0; i < perf_buffers; i++) { len[i] = strtoull(argv[5 + i], 0, 10); if ((len[i] + 1) * perf_sizes[i] > ROOM - UNDER - 65536) { fprintf(stderr, "too much data\n"); return 65; } perf_fill(i, len[i]); }
  for (int i = 0; i < perf_scalars; i++) num[i] = strtod(argv[5 + perf_buffers + i], 0);
#ifdef PROBE
  void *p[33]; for (int i = 0; i < perf_buffers; i++) { p[i] = buf[i]; probe_lo[i] = buf[i]; probe_hi[i] = buf[i] + (ROOM - UNDER - 65536); }
  probe_n = perf_buffers;
  alarm(5);
  perf_call(p, num, len);
  printf("@perf reach %llu", probe_accesses);
  for (int i = 0; i < perf_buffers; i++) printf(" %llu %llu", probe_reach[i], probe_under[i]);
  printf("\n");
  probe_again();
  for (int k = 0; k < 3; k++) perf_call(p, num, len);
  return 0;
#else
  for (int i = 0; i < perf_buffers; i++) if (perf_kinds[i] < 'a' && len[i]) { kept[i] = malloc(len[i] * perf_sizes[i]); memcpy(kept[i], buf[i], len[i] * perf_sizes[i]); }
  printf("@perf image %llu %p\n", (u64)_dyld_get_image_vmaddr_slide(0), perf_address());
  pthread_t t; pthread_create(&t, 0, perf_run, &j); pthread_join(t, 0);
  return 0;
#endif
}
