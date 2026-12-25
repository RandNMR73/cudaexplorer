// The main thread sleeps 200 times for 10 ms by a bare system call, which the library doesn't see, while other threads compute: one, or as many as the
// first argument says, so that they stand in line for a core and the sleeper doesn't. The time is a wait nobody can name, not a wait for a core.
#include <pthread.h>
#include <stdint.h>
#include <stdlib.h>
#include <sys/syscall.h>
#include <sys/time.h>
#include <unistd.h>

static volatile uint64_t sink;
static void *busy(void *arg) {
    for (uint64_t x = 1;; sink = x)
        for (int i = 0; i < 100000; i++) x = x * 6364136223846793005ull + 1;
    return arg;
}
int main(int argc, char **argv) {
    pthread_t t;
    for (int i = argc > 1 ? atoi(argv[1]) : 1; i; i--) pthread_create(&t, 0, busy, 0);
    for (int i = 0; i < 200; i++) {
        struct timeval ten = {0, 10000};
        syscall(SYS_select, 0, 0, 0, 0, &ten);
    }
}
