// 1,200 jobs of the same work. One in 100 is done while the thread asks for the efficient cores.
#include "../../../../labels/perf_label.h"
#include <pthread.h>
#include <stdio.h>
#include <sys/resource.h>

static __attribute__((noinline)) double same_work(int n) { double x = 1; for (int i = 0; i < n; i++) x = x * 1.0000001 + 0.5; return x; }

int main(void) {
    double total = 0;
    pthread_set_qos_class_self_np(QOS_CLASS_USER_INTERACTIVE, 0);
    for (int i = 0; i < 1200; i++) {
        int slow = i % 100 == 60;
        if (slow) setpriority(PRIO_DARWIN_THREAD, 0, PRIO_DARWIN_BG);
        {
            PERF_SCOPE("job");
            total += same_work(900000);
        }
        if (slow) setpriority(PRIO_DARWIN_THREAD, 0, 0);
    }
    printf("%g\n", total);
}
