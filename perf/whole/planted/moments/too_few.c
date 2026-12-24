// Six requests, one of them slow. Nothing can be said about why slow ones are slow.
#include "../../../labels/perf_label.h"
#include <unistd.h>

static volatile double total;
static double work(int n) { double x = 1; for (int i = 0; i < n; i++) x = x * 1.0000001 + 0.5; return x; }

int main(void) {
    for (int i = 0; i < 6; i++) {
        PERF_SCOPE("request");
        total += work(5000000);
        if (i == 3) usleep(60000);
    }
}
