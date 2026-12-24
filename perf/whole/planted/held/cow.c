// Takes snapshots by forking. Each child changes a byte in every page it inherited.
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/wait.h>
#include <unistd.h>
int main(void) {
    size_t size = 384u << 20;
    char *p = malloc(size);
    memset(p, 1, size);
    int ok = 0;
    for (int i = 0; i < 6; i++) {
        pid_t c = fork();
        if (c == 0) {
            for (size_t k = 0; k < size; k += 16384) p[k]++;
            _exit(p[0] == 2 ? 0 : 1);
        }
        int st;
        waitpid(c, &st, 0);
        ok += st == 0;
    }
    printf("%d\n", ok);
    return 0;
}
