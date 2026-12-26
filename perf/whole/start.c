// Starts the person's program for perf/whole.
//   start plain OUT COMMAND...        run it with nothing added (or with $PERF_WHOLE_ADD, for --once and to measure what our library costs, and with $PERF_WHOLE_SECONDS only between two times), wait for it, write what the kernel counted to OUT as "name value" lines
//   start nothing                     end at once, to measure what a start costs
//   start watched OUT LIBRARY COMMAND...  become it, with LIBRARY loaded. First five short sleeps, written to OUT, that line up our clock with the recorder's
#include <errno.h>
#include <libproc.h>
#include <mach/mach_time.h>
#include <pthread.h>
#include <signal.h>
#include <spawn.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/resource.h>
#include <sys/wait.h>
#include <unistd.h>

extern char **environ;
static volatile pid_t child;
static void pass_on(int s) { if (child > 0) kill(child, s); }

static void insert(const char *library) {
    const char *had = getenv("DYLD_INSERT_LIBRARIES");
    char *both;
    asprintf(&both, "%s%s%s", library, had && *had ? ":" : "", had ? had : "");
    setenv("DYLD_INSERT_LIBRARIES", both, 1);
}

static int plain(const char *out, char **cmd) {
    pid_t pid;
    signal(SIGINT, pass_on);
    signal(SIGTERM, pass_on);
    posix_spawnattr_t a;
    posix_spawnattr_init(&a);
    sigset_t dfl;
    sigemptyset(&dfl);
    sigaddset(&dfl, SIGINT);
    sigaddset(&dfl, SIGTERM);
    posix_spawnattr_setsigdefault(&a, &dfl);
    posix_spawnattr_setflags(&a, POSIX_SPAWN_SETSIGDEF);
    const char *add = getenv("PERF_WHOLE_ADD");
    if (add) insert(add);
    // a window of the run, in seconds from its start, for the library as times by the Mac's own clock
    const char *want = getenv("PERF_WHOLE_SECONDS");
    double from, until;
    char clock[64];
    uint64_t t0 = mach_absolute_time();
    if (want && sscanf(want, "%lf %lf", &from, &until) == 2) {
        snprintf(clock, sizeof clock, "%llu %llu", t0 + (uint64_t)(from * 24e6), t0 + (uint64_t)(until * 24e6));
        setenv("PERF_WHOLE_WINDOW", clock, 1);
    }
    int bad = posix_spawnp(&pid, cmd[0], 0, &a, cmd, environ);
    if (bad) return fprintf(stderr, "%s: %s\n", cmd[0], strerror(bad)), 126;
    child = pid;
    if (want) {                         // whoever waits for the window reads this while the program goes on
        char now[1200], done[1200];
        snprintf(now, sizeof now, "%s.new", out);
        snprintf(done, sizeof done, "%s.begun", out);
        FILE *b = fopen(now, "w");
        if (b) { fprintf(b, "pid %d\nstart %llu\n", pid, t0); fclose(b); rename(now, done); }
    }
    siginfo_t si;
    while (waitid(P_PID, pid, &si, WEXITED | WNOWAIT) && errno == EINTR) {}
    uint64_t t1 = mach_absolute_time();
    struct rusage_info_v6 r;
    int have = !proc_pid_rusage(pid, RUSAGE_INFO_V6, (rusage_info_t *)&r);
    int st;
    struct rusage u;
    while (wait4(pid, &st, 0, &u) < 0 && errno == EINTR) {}
    FILE *f = fopen(out, "w");
    if (!f && want) return WIFEXITED(st) ? WEXITSTATUS(st) : 128 + WTERMSIG(st);      // the window was read long ago, and its folder is gone
    if (!f) return perror(out), 1;
#define V(n, v) fprintf(f, "%s %llu\n", n, (unsigned long long)(v))
    V("pid", pid); V("start", t0); V("end", t1);
    V("status", WIFEXITED(st) ? WEXITSTATUS(st) : 128 + WTERMSIG(st));
    V("user_us", u.ru_utime.tv_sec * 1000000ull + u.ru_utime.tv_usec);
    V("system_us", u.ru_stime.tv_sec * 1000000ull + u.ru_stime.tv_usec);
    V("minor_faults", u.ru_minflt); V("major_faults", u.ru_majflt); V("chosen_switches", u.ru_nvcsw); V("forced_switches", u.ru_nivcsw);
    if (have) {
        V("runnable", r.ri_runnable_time); V("p_user", r.ri_user_ptime); V("p_system", r.ri_system_ptime);
        V("cpu_user", r.ri_user_time); V("cpu_system", r.ri_system_time);
        V("cycles", r.ri_cycles); V("p_cycles", r.ri_pcycles); V("instructions", r.ri_instructions);
        V("pageins", r.ri_pageins); V("disk_read", r.ri_diskio_bytesread); V("disk_written", r.ri_diskio_byteswritten);
        V("interrupt_wakeups", r.ri_interrupt_wkups); V("energy_nj", r.ri_energy_nj); V("p_energy_nj", r.ri_penergy_nj);
        V("p_instructions", r.ri_pinstructions); V("peak_bytes", r.ri_lifetime_max_phys_footprint);
    }
    fclose(f);
    return WIFEXITED(st) ? WEXITSTATUS(st) : 128 + WTERMSIG(st);
}

int main(int argc, char **argv) {
    if (argc == 2 && !strcmp(argv[1], "nothing")) return 0;
    if (argc >= 4 && !strcmp(argv[1], "plain")) return plain(argv[2], argv + 3);
    if (argc < 5 || strcmp(argv[1], "watched")) return fputs("start plain OUT COMMAND... | start watched OUT LIBRARY COMMAND...\n", stderr), 2;
    FILE *f = fopen(argv[2], "w");
    if (!f) return perror(argv[2]), 1;
    uint64_t tid;
    pthread_threadid_np(0, &tid);
    fprintf(f, "pid %d\ntid %llu\n", getpid(), tid);
    mach_timebase_info_data_t tb;
    mach_timebase_info(&tb);
    for (int i = 0; i < 5; i++) {
        uint64_t t = mach_absolute_time();
        mach_wait_until(t + 3000000ull * tb.denom / tb.numer);
        fprintf(f, "sleep %llu %llu\n", t, mach_absolute_time());
    }
    if (*argv[3]) insert(argv[3]);
    fprintf(f, "exec %llu\n", mach_absolute_time());
    fclose(f);
    execvp(argv[4], argv + 4);
    perror(argv[4]);
    return 126;
}
