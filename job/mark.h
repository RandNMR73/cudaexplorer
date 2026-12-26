/* Marks for a C or C++ program, one log for each process: steps, exchanges, input. Copy this one file.

     #include "mark.h"
     job_start("logs", rank, size);
     for (...) { job_step(items);  ...  long long t = job_now(); MPI_Allreduce(...); job_exchange("all_reduce", t, bytes, NULL, -1); }
     job_end();

   Then: python3 explorer.py job logs. What isn't marked counts as computing. Use it from one thread. For MPI programs, job/pmpi.c marks every call without changing the program. */
#ifndef JOB_MARK_H
#define JOB_MARK_H
#include <stdio.h>
#include <string.h>
#include <sys/resource.h>
#include <time.h>
#include <unistd.h>

static struct { FILE *f; long long last, step_at, cpu; int step, in_step; long items; } job_;

static inline long long job_clock_(clockid_t c) { struct timespec t; clock_gettime(c, &t); return t.tv_sec * 1000000000LL + t.tv_nsec; }
#ifdef __APPLE__                                      /* CLOCK_MONOTONIC counts whole microseconds there, and isn't the clock job/mark.py uses */
#define JOB_CLOCK CLOCK_UPTIME_RAW
#else
#define JOB_CLOCK CLOCK_MONOTONIC
#endif
static inline long long job_now(void) { return job_clock_(JOB_CLOCK); }

static inline void job_work_(long long until) {
  if (until > job_.last) { fprintf(job_.f, "[\"w\",%lld,%lld,\"between marks\"]\n", job_.last, until); job_.last = until; }
}

static inline int job_start(const char *folder, int rank, int world) {
  char path[4096], host[256] = "";
  snprintf(path, sizeof path, "%s/part_%05d.joblog", folder, rank);
  if (!(job_.f = fopen(path, "w"))) { perror(path); return -1; }
  gethostname(host, sizeof host - 1);
  for (char *c = host; *c; c++) if (*c == '.' || *c == '"' || *c == '\\') { *c = 0; break; }
  fprintf(job_.f, "{\"job log\": 1, \"rank\": %d, \"world\": %d, \"host\": \"%s\", \"process\": %d, \"kind\": \"cpu\", \"made_up\": false, \"clock\": {\"kind\": \"monotonic\", \"zero\": 0}}\n[\"g\",\"world\",[", rank, world, host, (int)getpid());
  for (int i = 0; i < world; i++) fprintf(job_.f, "%s%d", i ? "," : "", i);
  fprintf(job_.f, "],\"world\"]\n");
  job_.last = job_now(); job_.in_step = job_.step = 0;
  return 0;
}

/* A group of ranks, once, before its first exchange. */
static inline void job_group(const char *name, const int *ranks, int n) {
  if (!job_.f) return;
  fprintf(job_.f, "[\"g\",\"%s\",[", name);
  for (int i = 0; i < n; i++) fprintf(job_.f, "%s%d", i ? "," : "", ranks[i]);
  fprintf(job_.f, "],\"%s\"]\n", name);
}

/* op: all_reduce, all_gather, reduce_scatter, all_to_all, broadcast, reduce, gather, scatter, barrier, send, recv. group NULL is everyone; peer is the other rank of a send or receive, else -1. */
static inline void job_exchange(const char *op, long long began, long long bytes, const char *group, int peer) {
  if (!job_.f) return;
  long long t = job_now();
  job_work_(began);
  fprintf(job_.f, "[\"c\",\"%s\",%lld,%lld,%lld,\"%s\",", op, began, t, bytes, group ? group : "world");
  if (peer < 0) fprintf(job_.f, "null,null]\n"); else fprintf(job_.f, "%d,null]\n", peer);
  if (t > job_.last) job_.last = t;
}

/* kind: 'i' waiting for input, 'h' other work or waiting on the host, 'p' a copy. name: letters, digits and spaces. */
static inline void job_other(char kind, const char *name, long long began, long long bytes) {
  if (!job_.f) return;
  long long t = job_now();
  job_work_(began);
  fprintf(job_.f, "[\"%c\",%lld,%lld,\"%s\",%lld]\n", kind, began, t, name, bytes);
  if (t > job_.last) job_.last = t;
}

/* A step begins, and the one before it ends. items: how much work it has, or -1 when not known. */
static inline void job_step(long items) {
  if (!job_.f) return;
  long long t = job_now(), cpu = job_clock_(CLOCK_PROCESS_CPUTIME_ID);
  job_work_(t);
  if (job_.in_step) {
    fprintf(job_.f, "[\"s\",null,%d,%lld,%lld,", job_.step++, job_.step_at, t);
    if (job_.items < 0) fprintf(job_.f, "null,%lld]\n", cpu - job_.cpu); else fprintf(job_.f, "%ld,%lld]\n", job_.items, cpu - job_.cpu);
  }
  job_.in_step = 1; job_.step_at = t; job_.cpu = cpu; job_.items = items;
}

static inline void job_end(void) {
  if (!job_.f) return;
  struct rusage u;
  if (job_.in_step) job_step(-1); else job_work_(job_now());
  if (!getrusage(RUSAGE_SELF, &u)) {
#ifdef __APPLE__
    fprintf(job_.f, "[\"m\",%lld,null]\n", (long long)u.ru_maxrss);
#else
    fprintf(job_.f, "[\"m\",%lld,null]\n", (long long)u.ru_maxrss * 1024);
#endif
  }
  fprintf(job_.f, "[\"end\"]\n");
  fclose(job_.f);
  job_.f = NULL;
}
#endif
