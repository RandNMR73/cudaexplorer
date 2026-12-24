// A log that is forced to the disk after every line.
#include <fcntl.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>
int main(void) {
    char name[] = "/tmp/perf-sync-XXXXXX";
    int f = mkstemp(name);
    unlink(name);
    char line[64];
    for (int i = 0; i < 150; i++) {
        int n = snprintf(line, sizeof line, "event %d happened\n", i);
        if (write(f, line, n) != n) return 1;
        fcntl(f, F_FULLFSYNC);
    }
    close(f);
    puts("150 lines");
    return 0;
}
