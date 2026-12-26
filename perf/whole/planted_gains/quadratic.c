// Counts different words. `seen` looks through all it has for each new one, so its time grows with n * n. At small sizes `mix` still takes more. -DFIXED looks in a table.
#include "work.h"
__attribute__((noinline)) static uint64_t mix(uint64_t x) {
    CHAIN(x, 2000);                                     // LINE mix
    return x;
}
#ifdef FIXED
static uint64_t *table;
static size_t room;
__attribute__((noinline)) static int seen(const uint64_t *all, size_t have, uint64_t x) {
    (void)all; (void)have;
    size_t i = x % room;
    while (table[i] && table[i] != x) i = (i + 1) % room;
    if (table[i]) return 1;
    table[i] = x;
    return 0;
}
#else
__attribute__((noinline)) static int seen(const uint64_t *all, size_t have, uint64_t x) {
    for (size_t i = 0; i < have; i++) if (all[i] == x) return 1;       // LINE seen
    return 0;
}
#endif
int main(int argc, char **argv) {
    size_t n = argc > 1 ? strtoul(argv[1], 0, 10) : 20000, have = 0;
    uint64_t *all = malloc(n * sizeof *all);
#ifdef FIXED
    room = n * 2 + 1;
    table = calloc(room, sizeof *table);
#endif
    fast_core();
    for (size_t i = 0; i < n; i++) {
        uint64_t x = mix(i) | 1;
        if (!seen(all, have, x)) all[have++] = x;
    }
    printf("%zu\n", have);
}
