/* Marks every blocking MPI call of a program, and its waits, without changing it. MPI lets a tool stand between a program and the library (its profiling interface, PMPI).

     mpicc -O2 -shared -fPIC job/pmpi.c -o libjobmarks.so
     JOB_LOGS=logs mpirun -n 64 env LD_PRELOAD=$PWD/libjobmarks.so ./program
     python3 explorer.py job logs

   Steps: call MPI_Pcontrol(1) in the program where a step begins, or MPI_Pcontrol(2, items) to say how much work it has (an int). Without that the run is one step.
   Isend and Irecv are marked where the program waits for them (Wait, Waitall), so their times are the waiting only. Calls from several threads at once are not marked right.
   What isn't MPI counts as computing. Fortran programs need a library whose Fortran calls go through the C ones. */
#include <mpi.h>
#include <stdarg.h>
#include <stdlib.h>
#include <sys/stat.h>
#include "mark.h"

#define MOST_COMMS 1024
#define MOST_REQUESTS 65536
static struct { MPI_Comm comm; char name[16]; int size, *world; } comms[MOST_COMMS];
static struct { MPI_Request r; int peer, send; long long bytes; } open_[MOST_REQUESTS];
static int n_comms, n_open, me;

/* The place in `comms` of a communicator, with its ranks as ranks of the whole job. */
static int comm_of(MPI_Comm c) {
  for (int i = 0; i < n_comms; i++) if (comms[i].comm == c) return i;
  if (n_comms == MOST_COMMS) return 0;
  int i = n_comms, *mine;
  MPI_Group g, all;
  PMPI_Comm_size(c, &comms[i].size);
  mine = malloc(sizeof(int) * (size_t)comms[i].size);
  comms[i].world = malloc(sizeof(int) * (size_t)comms[i].size);
  if (!mine || !comms[i].world) abort();
  for (int k = 0; k < comms[i].size; k++) mine[k] = k;
  PMPI_Comm_group(c, &g);
  PMPI_Comm_group(MPI_COMM_WORLD, &all);
  PMPI_Group_translate_ranks(g, comms[i].size, mine, all, comms[i].world);
  PMPI_Group_free(&g);
  PMPI_Group_free(&all);
  free(mine);
  comms[i].comm = c;
  if (c == MPI_COMM_WORLD) snprintf(comms[i].name, sizeof comms[i].name, "world");
  else { snprintf(comms[i].name, sizeof comms[i].name, "comm%d", i); job_group(comms[i].name, comms[i].world, comms[i].size); }
  n_comms++;
  return i;
}
static long long bytes_of(int n, MPI_Datatype t) { int s = 0; PMPI_Type_size(t, &s); return (long long)n * s; }

static void begin(void) {
  int size;
  const char *folder = getenv("JOB_LOGS");
  if (!folder) folder = "job-logs";
  PMPI_Comm_rank(MPI_COMM_WORLD, &me);
  PMPI_Comm_size(MPI_COMM_WORLD, &size);
  mkdir(folder, 0777);
  job_start(folder, me, size);
  comm_of(MPI_COMM_WORLD);
}
int MPI_Init(int *argc, char ***argv) { int r = PMPI_Init(argc, argv); begin(); return r; }
int MPI_Init_thread(int *argc, char ***argv, int want, int *got) { int r = PMPI_Init_thread(argc, argv, want, got); begin(); return r; }
int MPI_Finalize(void) { job_end(); return PMPI_Finalize(); }
int MPI_Pcontrol(const int level, ...) {
  long items = -1;
  if (level == 2) { va_list a; va_start(a, level); items = va_arg(a, int); va_end(a); }
  if (level > 0) job_step(items);
  return MPI_SUCCESS;
}
/* A communicator's number can be used again after it is freed. */
int MPI_Comm_free(MPI_Comm *c) { for (int i = 1; i < n_comms; i++) if (comms[i].comm == *c) comms[i].comm = MPI_COMM_NULL; return PMPI_Comm_free(c); }

#define ALL(op, bytes, call) { long long t = job_now(); int r = call, i = comm_of(c); job_exchange(op, t, bytes, comms[i].name, -1); return r; }
int MPI_Barrier(MPI_Comm c) ALL("barrier", 0, PMPI_Barrier(c))
int MPI_Allreduce(const void *s, void *d, int n, MPI_Datatype t_, MPI_Op o, MPI_Comm c) ALL("all_reduce", bytes_of(n, t_), PMPI_Allreduce(s, d, n, t_, o, c))
int MPI_Bcast(void *b, int n, MPI_Datatype t_, int root, MPI_Comm c) ALL("broadcast", bytes_of(n, t_), PMPI_Bcast(b, n, t_, root, c))
int MPI_Reduce(const void *s, void *d, int n, MPI_Datatype t_, MPI_Op o, int root, MPI_Comm c) ALL("reduce", bytes_of(n, t_), PMPI_Reduce(s, d, n, t_, o, root, c))
int MPI_Allgather(const void *s, int n, MPI_Datatype t_, void *d, int m, MPI_Datatype u, MPI_Comm c) ALL("all_gather", bytes_of(m, u) * comms[comm_of(c)].size, PMPI_Allgather(s, n, t_, d, m, u, c))
int MPI_Alltoall(const void *s, int n, MPI_Datatype t_, void *d, int m, MPI_Datatype u, MPI_Comm c) ALL("all_to_all", bytes_of(m, u) * comms[comm_of(c)].size, PMPI_Alltoall(s, n, t_, d, m, u, c))
int MPI_Gather(const void *s, int n, MPI_Datatype t_, void *d, int m, MPI_Datatype u, int root, MPI_Comm c) ALL("gather", bytes_of(n, t_), PMPI_Gather(s, n, t_, d, m, u, root, c))
int MPI_Scatter(const void *s, int n, MPI_Datatype t_, void *d, int m, MPI_Datatype u, int root, MPI_Comm c) ALL("scatter", bytes_of(m, u), PMPI_Scatter(s, n, t_, d, m, u, root, c))

static int world_of(int rank, MPI_Comm c) { int i = comm_of(c); return rank >= 0 && rank < comms[i].size ? comms[i].world[rank] : -1; }
int MPI_Send(const void *b, int n, MPI_Datatype t_, int to, int tag, MPI_Comm c) {
  long long t = job_now();
  int r = PMPI_Send(b, n, t_, to, tag, c), p = world_of(to, c);
  if (p >= 0) job_exchange("send", t, bytes_of(n, t_), NULL, p);
  return r;
}
int MPI_Recv(void *b, int n, MPI_Datatype t_, int from, int tag, MPI_Comm c, MPI_Status *s) {
  MPI_Status mine;
  int got = 0;
  long long t = job_now();
  if (s == MPI_STATUS_IGNORE) s = &mine;
  int r = PMPI_Recv(b, n, t_, from, tag, c, s), p = world_of(s->MPI_SOURCE, c);
  PMPI_Get_count(s, t_, &got);
  if (p >= 0) job_exchange("recv", t, got > 0 ? bytes_of(got, t_) : 0, NULL, p);
  return r;
}
static void remember(MPI_Request r, int peer, int send, long long bytes) {
  if (n_open < MOST_REQUESTS && peer >= 0) { open_[n_open].r = r; open_[n_open].peer = peer; open_[n_open].send = send; open_[n_open++].bytes = bytes; }
}
int MPI_Isend(const void *b, int n, MPI_Datatype t_, int to, int tag, MPI_Comm c, MPI_Request *q) { int r = PMPI_Isend(b, n, t_, to, tag, c, q); remember(*q, world_of(to, c), 1, bytes_of(n, t_)); return r; }
int MPI_Irecv(void *b, int n, MPI_Datatype t_, int from, int tag, MPI_Comm c, MPI_Request *q) { int r = PMPI_Irecv(b, n, t_, from, tag, c, q); remember(*q, world_of(from, c), 0, bytes_of(n, t_)); return r; }
/* The order of posting is kept, so that the n-th send of a pair is its n-th receive. */
static void finished(MPI_Request r, long long t) {
  for (int i = 0; i < n_open; i++)
    if (open_[i].r == r) {
      job_exchange(open_[i].send ? "send" : "recv", t, open_[i].bytes, NULL, open_[i].peer);
      memmove(open_ + i, open_ + i + 1, sizeof open_[0] * (size_t)(--n_open - i));
      return;
    }
}
int MPI_Wait(MPI_Request *q, MPI_Status *s) { MPI_Request was = *q; long long t = job_now(); int r = PMPI_Wait(q, s); finished(was, t); return r; }
int MPI_Waitall(int n, MPI_Request q[], MPI_Status s[]) {
  MPI_Request *was = malloc(sizeof *was * (size_t)(n > 0 ? n : 1));
  if (!was) abort();
  memcpy(was, q, sizeof *was * (size_t)(n > 0 ? n : 0));
  long long t = job_now();
  int r = PMPI_Waitall(n, q, s);
  for (int i = 0; i < n; i++) finished(was[i], t);
  free(was);
  return r;
}
