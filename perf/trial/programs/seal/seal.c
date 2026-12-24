// Stretches a key: each round needs the one before it, by design: ./seal [SEED]
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>

int main(int argc, char **argv) {
    uint64_t a = 0x9e3779b97f4a7c15u ^ (argc > 1 ? (uint64_t)atoi(argv[1]) : 1), b = ~a;
    for (long i = 0; i < 200000000; i++) {
        a = (a ^ (b >> 29)) * 0xbf58476d1ce4e5b9u;
        b = (b + (a << 31 | a >> 33)) ^ a;
    }
    printf("%016llx%016llx\n", (unsigned long long)a, (unsigned long long)b);
    return 0;
}
