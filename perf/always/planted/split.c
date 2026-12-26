// heavy does three times the work of light, in turns of about a millisecond. work.h, when git's test writes one, adds to parse.
#include <stdio.h>
#include <stdlib.h>
static volatile double sink;
__attribute__((noinline)) static void heavy(long n) { double x = sink; for (long i = 0; i < n * 3; i++) x = x * 0.999999 + 1e-9; sink = x; }
__attribute__((noinline)) static void light(long n) { double x = sink; for (long i = 0; i < n; i++) x = x * 0.999998 + 1e-9; sink = x; }
int main(int argc, char **argv) {
    long turns = argc > 1 ? atol(argv[1]) : 1000;
    for (long i = 0; i < turns; i++) { heavy(200000); light(200000); }
    puts("done");
    return 0;
}
