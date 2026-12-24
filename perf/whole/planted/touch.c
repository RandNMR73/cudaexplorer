// Asks for fresh memory again and again and writes one byte in each page.
#include <stdio.h>
#include <sys/mman.h>
int main(void) {
    size_t size = 256u << 20, step = 16384;
    long sum = 0;
    for (int round = 0; round < 12; round++) {
        char *p = mmap(0, size, PROT_READ | PROT_WRITE, MAP_ANON | MAP_PRIVATE, -1, 0);
        if (p == MAP_FAILED) return 1;
        for (size_t i = 0; i < size; i += step)
            p[i] = (char)round;
        sum += p[step * 7];
        munmap(p, size);
    }
    printf("%ld\n", sum);
    return 0;
}
