/* shim.c: linked beside an unmodified program. It notes when each thread lived, what it counted, and how long it waited for a lock,
   and prints that at the end as lines beginning "@perf". It changes no result. */
#include <errno.h>
#include <fcntl.h>
#include <stdarg.h>
#include <mach/mach.h>
#include <mach/mach_time.h>
#include <pthread.h>
#include <stdatomic.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <sys/resource.h>
#include <string.h>
#include <time.h>
#include <unistd.h>
#include <mach-o/dyld.h>
typedef uint64_t u64;
extern int thread_selfcounts(uint32_t type, void *buf, size_t size);   /* {instructions, cycles} on P cores, then on E cores */
static u64 now(void) { return clock_gettime_nsec_np(CLOCK_UPTIME_RAW); }
static u64 kernel(void) {                          /* this thread's time inside the system, in ns */
  thread_basic_info_data_t b; mach_msg_type_number_t n = THREAD_BASIC_INFO_COUNT;
  if (thread_info(pthread_mach_thread_np(pthread_self()), THREAD_BASIC_INFO, (thread_info_t)&b, &n)) return 0;
  return b.system_time.seconds * 1000000000ull + b.system_time.microseconds * 1000ull;
}
static u64 cpu(void) { return clock_gettime_nsec_np(CLOCK_THREAD_CPUTIME_ID); }
#define SPANS 4096
typedef struct { u64 a, b; char kind; } Span;
typedef struct T { u64 e[10], tid, start, end, cpu, c[4], lock_wall, lock_cpu, locks, waits, join_wall, kernel; void *(*f)(void *); void *arg; void *caller; int n; Span *s; } T;
#define MOST 1024
static T *all[MOST];
static atomic_int count;
static __thread T *me;
static __thread int hot;               /* the last lock was contended, so its unlock may have to wake somebody */
static T first;
static T *begin(T *t) {
  int i = atomic_fetch_add(&count, 1);
  if (i < MOST) all[i] = t;
  pthread_threadid_np(0, &t->tid);
  t->s = calloc(SPANS, sizeof *t->s);
  if (t == &first) usleep(1);                      /* what it did before this isn't the program's */
  if (thread_selfcounts(6, t->e, sizeof t->e)) memset(t->e, 0, sizeof t->e);
  thread_selfcounts(2, t->c, sizeof t->c);
  t->kernel = kernel();
  t->cpu = cpu();
  t->start = now();
  return me = t;
}
static void finish(T *t) {
  if (t->end) return;
  t->end = now();
  t->cpu = cpu() - t->cpu;
  t->kernel = kernel() - t->kernel;
  u64 c[4] = {0};
  thread_selfcounts(2, c, sizeof c);
  for (int i = 0; i < 4; i++) t->c[i] = c[i] - t->c[i];
  if (t->cpu > 5000000) usleep(1);                 /* the energy is only added up when a thread leaves its core. A short thread isn't held up for it */
  u64 e[10];
  if (thread_selfcounts(6, e, sizeof e)) memset(e, 0, sizeof e);
  for (int i = 0; i < 10; i++) t->e[i] = e[i] > t->e[i] ? e[i] - t->e[i] : 0;
}
static void span(char kind, u64 a, u64 b) {      /* neighbours of one kind less than 20 us apart become one */
  T *t = me;
  if (!t || !t->s) return;
  if (t->n && t->s[t->n - 1].kind == kind && a - t->s[t->n - 1].b < 20000) { t->s[t->n - 1].b = b; return; }
  if (t->n < SPANS) t->s[t->n++] = (Span){a, b, kind};
}
static void ended(void *t) { finish(t); }
static void *body(void *v) {
  T *t = v; void *r;
  begin(t);
  pthread_cleanup_push(ended, t);
  r = t->f(t->arg);
  pthread_cleanup_pop(1);
  return r;
}
static int my_create(pthread_t *out, const pthread_attr_t *attr, void *(*f)(void *), void *arg) {
  T *t = calloc(1, sizeof *t);
  t->f = f; t->arg = arg; t->caller = __builtin_return_address(0);
  return pthread_create(out, attr, body, t);
}
static int my_join(pthread_t t, void **r) {
  u64 a = now(); int e = pthread_join(t, r); u64 b = now();
  if (me) { me->join_wall += b - a; span('j', a, b); }
  return e;
}
static int my_lock(pthread_mutex_t *m) {
  int e = pthread_mutex_trylock(m);
  if (me) me->locks++;
  hot = 0;
  if (e != EBUSY) return e;
  u64 a = now(), c = cpu();
  e = pthread_mutex_lock(m);
  u64 b = now();
  if (me) { me->lock_cpu += cpu() - c; me->lock_wall += b - a; me->waits++; span('l', a, b); }
  hot = 1;
  return e;
}
static int my_unlock(pthread_mutex_t *m) {
  if (!hot) return pthread_mutex_unlock(m);
  u64 a = now(), c = cpu(); int e = pthread_mutex_unlock(m);
  if (me) { me->lock_cpu += cpu() - c; me->lock_wall += now() - a; }
  return e;
}
/* Files it asked for and didn't get, one a line in a file beside it: written at once, since a program that goes on without its data often crashes. */
static int noted = -1;
static atomic_int notes;
static void missed(const char *path) {
  int e = errno;
  size_t n = path ? strnlen(path, 1001) : 0;
  if (noted >= 0 && n && n < 1001 && (e == ENOENT || e == EPERM || e == EACCES) && atomic_fetch_add(&notes, 1) < 64) {
    char line[1002];
    memcpy(line, path, n); line[n] = '\n';
    (void)!write(noted, line, n + 1);
  }
  errno = e;
}
static int my_open(const char *path, int how, ...) {
  va_list v; va_start(v, how); int mode = how & O_CREAT ? va_arg(v, int) : 0; va_end(v);
  int f = open(path, how, mode);
  if (f < 0) missed(path);
  return f;
}
static FILE *my_fopen(const char *path, const char *how) {
  FILE *f = fopen(path, how);
  if (!f) missed(path);
  return f;
}
#define SWAP(new_, old) __attribute__((used, section("__DATA,__interpose"))) static const struct { const void *n, *o; } swap_##old = {new_, old};
SWAP(my_create, pthread_create) SWAP(my_join, pthread_join) SWAP(my_lock, pthread_mutex_lock) SWAP(my_unlock, pthread_mutex_unlock)
SWAP(my_open, open) SWAP(my_fopen, fopen)
static void report(void) {
  finish(&first);
  int n = atomic_load(&count);
  if (n > MOST) n = MOST;
  fflush(stdout);
  struct rusage r;
  getrusage(RUSAGE_SELF, &r);
  printf("\n@perf faults %ld\n", r.ru_minflt + r.ru_majflt);
  printf("@perf image %llu\n", (u64)_dyld_get_image_vmaddr_slide(0));
  for (int i = 0; i < n; i++) {
    T *t = all[i];
    if (!t->end) finish(t);
    printf("@perf thread %llu %llu %llu %llu %llu %llu %llu %llu %llu %llu %llu %llu %llu %llu\n", t->tid, t->start, t->end, t->cpu, t->c[0], t->c[1], t->c[2], t->c[3],
           t->lock_wall, t->lock_cpu, t->locks, t->waits, t->join_wall, t->kernel);
    printf("@perf joules %llu", t->tid);
    for (int k = 0; k < 10; k++) printf(" %llu", t->e[k]);
    printf("\n");
    for (int k = 0; k < t->n; k++) printf("@perf span %llu %c %llu %llu\n", t->tid, t->s[k].kind, t->s[k].a, t->s[k].b);
  }
  fflush(stdout);
}
__attribute__((constructor)) static void start(void) {
  pthread_set_qos_class_self_np(QOS_CLASS_USER_INTERACTIVE, 0);      /* asks for performance cores; new threads inherit it */
  noted = open("perf-opens", O_WRONLY | O_CREAT | O_APPEND | O_CLOEXEC, 0600);
  begin(&first);
  atexit(report);
}
