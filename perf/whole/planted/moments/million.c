// A million labels around almost nothing. With an argument, the same loop with no labels.
#include "../../../labels/perf_label.h"
#include <mach/mach_time.h>
#include <stdio.h>

static __attribute__((noinline)) double tiny(double x) { for (int i = 0; i < 20; i++) x = x * 1.0000001 + 0.5; return x; }

int main(int argc, char **argv) {
    double x = 1;
    uint64_t a = mach_absolute_time();
    if (argc > 1) for (int i = 0; i < 1000000; i++) x = tiny(x);
    else for (int i = 0; i < 1000000; i++) { PERF_SCOPE("tiny"); x = tiny(x); }
    uint64_t b = mach_absolute_time();
    printf("%g %.2f ns each\n", x, (b - a) * 125 / 3.0 / 1e6);
}
