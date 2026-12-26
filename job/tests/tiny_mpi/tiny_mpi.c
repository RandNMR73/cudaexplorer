/* The stand-in's library: PMPI_ names only, and the few MPI_ names job/pmpi.c leaves alone. PMPI_Init starts TINY_MPI_N - 1 more processes. */
#include "mpi.h"
#include <sched.h>
#include <stdatomic.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mman.h>
#include <sys/wait.h>
#include <unistd.h>

#define RANKS 16
#define ROOM (1 << 20)
typedef struct { _Atomic int full; int bytes; char data[ROOM]; } Box;
typedef struct { _Atomic int came, turn; char slot[RANKS][ROOM]; Box box[RANKS][RANKS]; } Shared;
static Shared *S;
static int me, n = 1;
static pid_t others[RANKS];
static struct { int used, send, peer, bytes; void *to; } q[256];

static void no(const char *what) { fprintf(stderr, "tiny_mpi: no %s\n", what); abort(); }
static void fits(long bytes) { if (bytes > ROOM) no("room for a message this large"); }
static void meet(void) {
  int turn = atomic_load(&S->turn);
  if (atomic_fetch_add(&S->came, 1) == n - 1) { atomic_store(&S->came, 0); atomic_fetch_add(&S->turn, 1); }
  else while (atomic_load(&S->turn) == turn) sched_yield();
}
int PMPI_Init(int *a, char ***b) {
  (void)a; (void)b;
  const char *want = getenv("TINY_MPI_N");
  n = want ? atoi(want) : 1;
  if (n < 1 || n > RANKS) no("such number of processes");
  S = mmap(NULL, sizeof *S, PROT_READ | PROT_WRITE, MAP_SHARED | MAP_ANON, -1, 0);
  if (S == MAP_FAILED) no("shared memory");
  for (int i = 1; i < n; i++) { pid_t p = fork(); if (p < 0) no("more processes"); if (p == 0) { me = i; break; } others[i] = p; }
  const char *limit = getenv("TINY_MPI_SECONDS");
  alarm(limit ? (unsigned)atoi(limit) : 60);                 /* in every process: when one dies the others would wait for it for ever */
  meet();
  return 0;
}
int PMPI_Init_thread(int *a, char ***b, int want, int *got) { *got = want; return PMPI_Init(a, b); }
int PMPI_Finalize(void) { meet(); if (me) { fflush(NULL); _exit(0); } /* its own processes only: a shell can give it others, such as the reader of its output */ for (int i = 1; i < n; i++) waitpid(others[i], NULL, 0); return 0; }
int PMPI_Comm_rank(MPI_Comm c, int *r) { (void)c; *r = me; return 0; }
int PMPI_Comm_size(MPI_Comm c, int *s) { (void)c; *s = n; return 0; }
int MPI_Comm_rank(MPI_Comm c, int *r) { return PMPI_Comm_rank(c, r); }
int MPI_Comm_size(MPI_Comm c, int *s) { return PMPI_Comm_size(c, s); }
int PMPI_Comm_group(MPI_Comm c, MPI_Group *g) { *g = c; return 0; }
int PMPI_Comm_free(MPI_Comm *c) { *c = MPI_COMM_NULL; return 0; }
int PMPI_Group_translate_ranks(MPI_Group a, int k, const int *from, MPI_Group b, int *to) { (void)a; (void)b; memcpy(to, from, sizeof(int) * (size_t)k); return 0; }
int PMPI_Group_free(MPI_Group *g) { *g = 0; return 0; }
int PMPI_Type_size(MPI_Datatype t, int *s) { *s = t; return 0; }
int PMPI_Get_count(const MPI_Status *s, MPI_Datatype t, int *k) { *k = s->bytes / t; return 0; }
int PMPI_Barrier(MPI_Comm c) { (void)c; meet(); return 0; }
int PMPI_Allreduce(const void *s, void *d, int k, MPI_Datatype t, MPI_Op o, MPI_Comm c) {
  (void)c;
  if (t != MPI_DOUBLE) no("all-reduce but of doubles");
  fits((long)k * t);
  memcpy(S->slot[me], s, (size_t)k * 8);
  meet();
  double *out = d;
  for (int i = 0; i < k; i++) { double x = ((double *)S->slot[0])[i]; for (int r = 1; r < n; r++) { double y = ((double *)S->slot[r])[i]; x = o == MPI_SUM ? x + y : y > x ? y : x; } out[i] = x; }
  meet();
  return 0;
}
int PMPI_Bcast(void *b, int k, MPI_Datatype t, int root, MPI_Comm c) { (void)c; fits((long)k * t); if (me == root) memcpy(S->slot[root], b, (size_t)k * (size_t)t); meet(); if (me != root) memcpy(b, S->slot[root], (size_t)k * (size_t)t); meet(); return 0; }
int PMPI_Reduce(const void *s, void *d, int k, MPI_Datatype t, MPI_Op o, int root, MPI_Comm c) { (void)s; (void)d; (void)k; (void)t; (void)o; (void)root; (void)c; no("reduce"); return 1; }
int PMPI_Allgather(const void *s, int k, MPI_Datatype t, void *d, int m, MPI_Datatype u, MPI_Comm c) { (void)s; (void)k; (void)t; (void)d; (void)m; (void)u; (void)c; no("all-gather"); return 1; }
int PMPI_Alltoall(const void *s, int k, MPI_Datatype t, void *d, int m, MPI_Datatype u, MPI_Comm c) { (void)s; (void)k; (void)t; (void)d; (void)m; (void)u; (void)c; no("all-to-all"); return 1; }
int PMPI_Gather(const void *s, int k, MPI_Datatype t, void *d, int m, MPI_Datatype u, int r, MPI_Comm c) { (void)s; (void)k; (void)t; (void)d; (void)m; (void)u; (void)r; (void)c; no("gather"); return 1; }
int PMPI_Scatter(const void *s, int k, MPI_Datatype t, void *d, int m, MPI_Datatype u, int r, MPI_Comm c) { (void)s; (void)k; (void)t; (void)d; (void)m; (void)u; (void)r; (void)c; no("scatter"); return 1; }
int PMPI_Send(const void *b, int k, MPI_Datatype t, int to, int tag, MPI_Comm c) {
  (void)tag; (void)c;
  Box *x = &S->box[me][to];
  fits((long)k * t);
  while (atomic_load(&x->full)) sched_yield();
  x->bytes = k * t; memcpy(x->data, b, (size_t)x->bytes);
  atomic_store(&x->full, 1);
  return 0;
}
int PMPI_Recv(void *b, int k, MPI_Datatype t, int from, int tag, MPI_Comm c, MPI_Status *s) {
  (void)tag; (void)c;
  Box *x = &S->box[from][me];
  while (!atomic_load(&x->full)) sched_yield();
  if (x->bytes > k * t) no("room in the receiver's buffer");
  memcpy(b, x->data, (size_t)x->bytes);
  if (s) { s->MPI_SOURCE = from; s->bytes = x->bytes; }
  atomic_store(&x->full, 0);
  return 0;
}
static int request(int send, int peer, int bytes, void *to) { for (int i = 0; i < 256; i++) if (!q[i].used) { q[i].used = 1; q[i].send = send; q[i].peer = peer; q[i].bytes = bytes; q[i].to = to; return i + 1; } no("more requests"); return 0; }
int PMPI_Isend(const void *b, int k, MPI_Datatype t, int to, int tag, MPI_Comm c, MPI_Request *r) { *r = request(1, to, k * t, NULL); return PMPI_Send(b, k, t, to, tag, c); }
int PMPI_Irecv(void *b, int k, MPI_Datatype t, int from, int tag, MPI_Comm c, MPI_Request *r) { (void)tag; (void)c; *r = request(0, from, k * t, b); return 0; }
int PMPI_Wait(MPI_Request *r, MPI_Status *s) { int i = *r - 1; if (i < 0) return 0; if (!q[i].send) PMPI_Recv(q[i].to, q[i].bytes, 1, q[i].peer, 0, 1, s); q[i].used = 0; *r = 0; return 0; }
int PMPI_Waitall(int k, MPI_Request r[], MPI_Status s[]) { (void)s; for (int i = 0; i < k; i++) PMPI_Wait(&r[i], MPI_STATUS_IGNORE); return 0; }
