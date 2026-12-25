// The main thread sleeps 200 times for 10 ms by a bare system call, which the library doesn't see, while another thread computes. The time is a wait nobody can name, not a wait for a core.
#include <pthread.h>
#include <stdint.h>
#include <sys/syscall.h>
#include <sys/time.h>
#include <unistd.h>

static volatile uint64_t sink;
static void *busy(void *arg) {
    for (uint64_t x = 1;; sink = x)
        for (int i = 0; i < 100000; i++) x = x * 6364136223846793005ull + 1;
    return arg;
}
int main(void) {
    pthread_t t;
    pthread_create(&t, 0, busy, 0);
    for (int i = 0; i < 200; i++) {
        struct timeval ten = {0, 10000};
        syscall(SYS_select, 0, 0, 0, 0, &ten);
    }
}
