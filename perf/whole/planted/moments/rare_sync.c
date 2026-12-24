// 2,000 requests of about 0.3 ms. One in 200 also forces a file to the disk.
#include "../../../labels/perf_label.h"
#include <fcntl.h>
#include <stdio.h>
#include <unistd.h>

static double parse(int n) { double x = 1; for (int i = 0; i < n; i++) x = x * 1.0000001 + 0.5; return x; }
static double total;

int main(void) {
    char path[] = "/tmp/planted.XXXXXX";
    int f = mkstemp(path);
    unlink(path);
    for (int i = 0; i < 2000; i++) {
        PERF_SCOPE("request");
        total += parse(250000);
        if (i % 200 == 199) {
            write(f, "entry\n", 6);
            fcntl(f, F_FULLFSYNC);
        }
    }
    printf("%g\n", total);
}
