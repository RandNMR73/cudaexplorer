/* Heat in a plate, shared out among processes by rows: a small, real MPI program to try the job view on.

     mpicc -O2 heat.c -o heat && mpirun -n 4 ./heat 60 2 200           rank 2 gets 200% more rows
     ./heat STEPS RANK MORE      MORE < 0: that rank goes over the same rows more often instead, like a slower processor

   Every step sends the edge rows to the neighbours and adds up how much changed. MPI_Pcontrol says where a step begins and how many rows it has: job/pmpi.c takes it from there. */
#include <math.h>
#include <mpi.h>
#include <stdio.h>
#include <stdlib.h>

#define WIDE 2048
#define ROWS 400

int main(int argc, char **argv) {
  int rank, size, steps = argc > 1 ? atoi(argv[1]) : 60, odd = argc > 2 ? atoi(argv[2]) : 0, more = argc > 3 ? atoi(argv[3]) : 0;
  MPI_Init(&argc, &argv);
  MPI_Comm_rank(MPI_COMM_WORLD, &rank);
  MPI_Comm_size(MPI_COMM_WORLD, &size);
  int rows = ROWS * (rank == odd && more > 0 ? 100 + more : 100) / 100, times = rank == odd && more < 0 ? 1 - more / 100 : 1;
  double *a = calloc((size_t)(rows + 2) * WIDE, sizeof *a), *b = calloc((size_t)(rows + 2) * WIDE, sizeof *b), sum = 0;
  if (!a || !b) return 1;
  for (int x = 0; x < WIDE; x++) a[WIDE + x] = b[WIDE + x] = 100;                   /* every rank gets the same kind of data: rows of zeros are faster on some processors */
  for (int s = 0; s < steps; s++) {
    MPI_Pcontrol(2, rows);
    MPI_Request q[4];
    int n = 0;
    if (rank > 0) { MPI_Irecv(a, WIDE, MPI_DOUBLE, rank - 1, 0, MPI_COMM_WORLD, &q[n++]); MPI_Isend(a + WIDE, WIDE, MPI_DOUBLE, rank - 1, 0, MPI_COMM_WORLD, &q[n++]); }
    if (rank < size - 1) { MPI_Irecv(a + (size_t)(rows + 1) * WIDE, WIDE, MPI_DOUBLE, rank + 1, 0, MPI_COMM_WORLD, &q[n++]); MPI_Isend(a + (size_t)rows * WIDE, WIDE, MPI_DOUBLE, rank + 1, 0, MPI_COMM_WORLD, &q[n++]); }
    MPI_Waitall(n, q, MPI_STATUSES_IGNORE);
    double change = 0;
    for (int t = 0; t < times; t++) {
      change = 0;
      for (int y = 1; y <= rows; y++)
        for (int x = 1; x < WIDE - 1; x++) {
          size_t i = (size_t)y * WIDE + (size_t)x;
          b[i] = 0.25 * (a[i - 1] + a[i + 1] + a[i - WIDE] + a[i + WIDE]);
          change += fabs(b[i] - a[i]);
        }
    }
    double *c = a; a = b; b = c;
    MPI_Allreduce(&change, &sum, 1, MPI_DOUBLE, MPI_SUM, MPI_COMM_WORLD);
  }
  if (rank == 0) printf("%d processes, %d steps, the last one changed %.3f\n", size, steps, sum);
  free(a); free(b);
  MPI_Finalize();
  return 0;
}
