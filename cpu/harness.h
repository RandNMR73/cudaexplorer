/* harness.h: runs one kernel and prints what the core counted. core.py writes the few lines around it (the kernel's
   declaration, its arguments and CALL). Reads: bench MODE N SAMPLES MIN_US DUMP COUNT... SCALAR... ; MODE is time or dump. */
#include <libproc.h>
#include <pthread.h>
#include <stddef.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/resource.h>
#include <time.h>
#include <unistd.h>

typedef struct { const char *name, *type; size_t size; int out; } Param;
#define MOST 16                                    /* core.py refuses a kernel with more of either */
static void *buf[MOST], *pristine[MOST];
static size_t count_[MOST];
static double scalar_[MOST];
static void (*restore_)(void), (*dump_)(FILE *);        /* set for a function called through calls/, which makes its own buffers (anyfn.py) */

/* On-core time. Under Rosetta 2 CLOCK_THREAD_CPUTIME_ID counts 24 MHz ticks and calls them nanoseconds (measured:
   cycles over it gave 110 GHz), so a translated build asks getrusage, which is right in both, to the microsecond. */
static uint64_t on_core(void) {
#if defined(__x86_64__)
  struct rusage r;
  getrusage(RUSAGE_SELF, &r);
  return ((uint64_t)(r.ru_utime.tv_sec + r.ru_stime.tv_sec) * 1000000ull + r.ru_utime.tv_usec + r.ru_stime.tv_usec) * 1000ull;
#else
  return clock_gettime_nsec_np(CLOCK_THREAD_CPUTIME_ID);
#endif
}

typedef struct { uint64_t wall, cpu, cycles, instructions, pcycles; } Tick;
static Tick tick(void) {
  struct rusage_info_v6 u;
  memset(&u, 0, sizeof u);
  proc_pid_rusage(getpid(), RUSAGE_INFO_V6, (rusage_info_t *)&u);
  Tick t = {clock_gettime_nsec_np(CLOCK_UPTIME_RAW), on_core(), u.ri_cycles,
            u.ri_instructions, u.ri_pcycles};
  return t;
}

/* the same bits in every build, so two architectures can be compared: small values, so nothing overflows soon */
static void fill(void *p, const char *type, size_t n, uint32_t seed) {
  uint32_t s = seed * 2654435761u + 1;
  for (size_t i = 0; i < n; i++) {
    s ^= s << 13; s ^= s >> 17; s ^= s << 5;
    if (!strcmp(type, "float")) ((float *)p)[i] = 0.5f + (float)(s >> 9) / 8388608.0f;
    else if (!strcmp(type, "double")) ((double *)p)[i] = 0.5 + (double)(s >> 9) / 8388608.0;
    else if (strstr(type, "64")) ((int64_t *)p)[i] = s & 63;
    else if (strstr(type, "16")) ((int16_t *)p)[i] = (int16_t)(s & 63);
    else if (strstr(type, "8")) ((int8_t *)p)[i] = (int8_t)(s & 63);
    else ((int32_t *)p)[i] = (int32_t)(s & 63);
  }
}

static void run(const Param *ps, int np, int ns, void (*call)(size_t), int argc, char **argv) {
  if (np > MOST || ns > MOST || argc != 6 + np + ns) { fprintf(stderr, "harness: bad arguments\n"); exit(64); }
  const int dump = !strcmp(argv[1], "dump");
  const size_t n = strtoull(argv[2], 0, 10);
  const int samples = atoi(argv[3]);
  const uint64_t min_ns = strtoull(argv[4], 0, 10) * 1000;
  for (int i = 0; i < ns; i++) scalar_[i] = strtod(argv[6 + np + i], 0);      /* they may depend on n */
  pthread_set_qos_class_self_np(QOS_CLASS_USER_INTERACTIVE, 0);     /* asks for a performance core */
  for (int i = 0; i < np; i++) {
    count_[i] = strtoull(argv[6 + i], 0, 10);
    const size_t bytes = count_[i] * ps[i].size;
    char *raw = 0;
    if (posix_memalign((void **)&raw, 16384, bytes + 16384)) { fprintf(stderr, "harness: out of memory\n"); exit(65); }
    buf[i] = raw + 256 * i;                       /* apart, so two buffers never share a page offset */
    fill(buf[i], ps[i].type, count_[i], (uint32_t)i + 1);
    if (ps[i].out) { pristine[i] = malloc(bytes + 1); memcpy(pristine[i], buf[i], bytes); }
  }
#define RESTORE if (restore_) restore_(); else for (int i = 0; i < np; i++) if (ps[i].out) memcpy(buf[i], pristine[i], count_[i] * ps[i].size)
  if (dump) {
    call(n);
    FILE *f = fopen(argv[5], "wb");
    if (!f) { fprintf(stderr, "harness: cannot write the result\n"); exit(66); }
    if (dump_) dump_(f);
    for (int i = 0; i < np; i++) if (ps[i].out) fwrite(buf[i], ps[i].size, count_[i], f);
    fclose(f);
    return;
  }
  /* calls per sample, from on-core time: at least MIN_US of work, so the counters' own cost disappears */
  uint64_t calls = 1;
  for (;;) {
    RESTORE;
    call(n);
    uint64_t t = on_core();
    for (uint64_t c = 0; c < calls; c++) call(n);
    t = on_core() - t;
    if (t >= min_ns || calls > (1ull << 30)) break;
    calls = t < min_ns / 16 ? calls * 8 : calls * 2;
  }
  const uint64_t deadline = clock_gettime_nsec_np(CLOCK_UPTIME_RAW) + 4000000000ull;
  for (int s = 0; s < samples; s++) {
    RESTORE;
    call(n);                                      /* warm, untimed */
    const Tick a = tick();
    for (uint64_t c = 0; c < calls; c++) call(n);
    const Tick b = tick();
    printf("S %llu %llu %llu %llu %llu %llu\n", (unsigned long long)calls, (unsigned long long)(b.wall - a.wall),
           (unsigned long long)(b.cpu - a.cpu), (unsigned long long)(b.cycles - a.cycles),
           (unsigned long long)(b.instructions - a.instructions), (unsigned long long)(b.pcycles - a.pcycles));
    if (clock_gettime_nsec_np(CLOCK_UPTIME_RAW) > deadline && s >= 2) break;
  }
}
