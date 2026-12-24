// Healthy: one long calculation that needs nothing from anybody.
#include <stdio.h>
int main(void) {
    double x = 0.5, s = 0;
    for (long i = 0; i < 900000000; i++) {
        x = x * 0.999999 + 0.0000003;
        s += x;
    }
    printf("%f\n", s);
    return 0;
}
