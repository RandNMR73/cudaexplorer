// Writes its output one byte at a time, without a buffer.
#include <fcntl.h>
#include <stdio.h>
#include <unistd.h>
int main(void) {
    int f = open("/dev/null", O_WRONLY);
    long n = 0;
    for (int i = 0; i < 4000000; i++)
        n += write(f, "x", 1);
    printf("%ld\n", n);
    return 0;
}
