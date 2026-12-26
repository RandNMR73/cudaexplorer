/* A stand-in for MPI, for tests on a computer without one: just what job/pmpi.c and job/examples/heat.c use, for processes of one computer that share memory. Not for real work. */
#ifndef TINY_MPI_H
#define TINY_MPI_H
#include <stddef.h>
typedef int MPI_Comm, MPI_Datatype, MPI_Op, MPI_Request, MPI_Group;
typedef struct { int MPI_SOURCE, MPI_TAG, MPI_ERROR, bytes; } MPI_Status;
#define MPI_SUCCESS 0
#define MPI_COMM_WORLD 1
#define MPI_COMM_NULL 0
#define MPI_DOUBLE 8
#define MPI_INT 4
#define MPI_BYTE 1
#define MPI_SUM 1
#define MPI_MAX 2
#define MPI_STATUS_IGNORE ((MPI_Status *)0)
#define MPI_STATUSES_IGNORE ((MPI_Status *)0)
#define TINY(ret, name, args) ret MPI_##name args; ret PMPI_##name args
TINY(int, Init, (int *, char ***));
TINY(int, Init_thread, (int *, char ***, int, int *));
TINY(int, Finalize, (void));
int MPI_Pcontrol(const int, ...);
TINY(int, Comm_rank, (MPI_Comm, int *));
TINY(int, Comm_size, (MPI_Comm, int *));
TINY(int, Comm_group, (MPI_Comm, MPI_Group *));
TINY(int, Comm_free, (MPI_Comm *));
TINY(int, Group_translate_ranks, (MPI_Group, int, const int *, MPI_Group, int *));
TINY(int, Group_free, (MPI_Group *));
TINY(int, Type_size, (MPI_Datatype, int *));
TINY(int, Get_count, (const MPI_Status *, MPI_Datatype, int *));
TINY(int, Barrier, (MPI_Comm));
TINY(int, Allreduce, (const void *, void *, int, MPI_Datatype, MPI_Op, MPI_Comm));
TINY(int, Bcast, (void *, int, MPI_Datatype, int, MPI_Comm));
TINY(int, Reduce, (const void *, void *, int, MPI_Datatype, MPI_Op, int, MPI_Comm));
TINY(int, Allgather, (const void *, int, MPI_Datatype, void *, int, MPI_Datatype, MPI_Comm));
TINY(int, Alltoall, (const void *, int, MPI_Datatype, void *, int, MPI_Datatype, MPI_Comm));
TINY(int, Gather, (const void *, int, MPI_Datatype, void *, int, MPI_Datatype, int, MPI_Comm));
TINY(int, Scatter, (const void *, int, MPI_Datatype, void *, int, MPI_Datatype, int, MPI_Comm));
TINY(int, Send, (const void *, int, MPI_Datatype, int, int, MPI_Comm));
TINY(int, Recv, (void *, int, MPI_Datatype, int, int, MPI_Comm, MPI_Status *));
TINY(int, Isend, (const void *, int, MPI_Datatype, int, int, MPI_Comm, MPI_Request *));
TINY(int, Irecv, (void *, int, MPI_Datatype, int, int, MPI_Comm, MPI_Request *));
TINY(int, Wait, (MPI_Request *, MPI_Status *));
TINY(int, Waitall, (int, MPI_Request[], MPI_Status[]));
#endif
