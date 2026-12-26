#include <stdio.h>
#include <stdlib.h>
#define N (1 << 23)
static unsigned next[N], name[N];
__attribute__((noinline)) unsigned walk(unsigned at, long steps) {
    for (long i = 0; i < steps; i++)
        at = next[at];
    return at;
}
int main(void) {
    for (unsigned i = 0; i < N; i++) next[i] = i;
    unsigned long long r = 88172645463325252ull;
    for (unsigned i = N - 1; i > 0; i--) {
        r ^= r << 13; r ^= r >> 7; r ^= r << 17;
        unsigned j = r % i, t = next[i]; next[i] = next[j]; next[j] = t;
    }
    unsigned at = 0;                    /* number them in the order they are visited */
    for (unsigned i = 0; i < N; i++) { name[i] = at; at = next[at]; }
    for (unsigned i = 0; i < N; i++) next[i] = (i + 1) % N;
    printf("%u\n", name[walk(0, 12000000)]);
    return 0;
}
