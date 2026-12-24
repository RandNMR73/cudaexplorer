// Builds and throws away many small strings of different sizes.
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
int main(void) {
    enum { KEEP = 512 };
    char *kept[KEEP] = {0};
    unsigned r = 1;
    long n = 0;
    for (int i = 0; i < 25000000; i++) {
        r = r * 1103515245u + 12345u;
        int k = (r >> 16) % KEEP;
        free(kept[k]);
        kept[k] = malloc(16 + (r >> 8) % 400);
        kept[k][0] = (char)i;
        n += kept[k][0];
    }
    printf("%ld\n", n);
    return 0;
}
