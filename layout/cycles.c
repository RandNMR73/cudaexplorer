/* cycles.c: linked into the plain build, to say at its end how many cycles and instructions all its threads took. The system counts them, so nothing is slowed. */
#include <libproc.h>
#include <stdio.h>
#include <stdlib.h>
#include <sys/resource.h>
#include <unistd.h>
static void ended(void) {
  struct rusage_info_v4 r;
  const char *f = getenv("LAYOUT_CYCLES");
  FILE *o = f && !proc_pid_rusage(getpid(), RUSAGE_INFO_V4, (rusage_info_t *)&r) ? fopen(f, "w") : 0;
  if (o) { fprintf(o, "%llu %llu %llu\n", r.ri_cycles, r.ri_instructions, r.ri_user_time + r.ri_system_time); fclose(o); }
}
__attribute__((constructor)) static void begin(void) { atexit(ended); }
