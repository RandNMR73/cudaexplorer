// Asks another program for every answer, with fork and exec.
#include <stdio.h>
#include <sys/wait.h>
#include <unistd.h>
int main(void) {
    int n = 0;
    for (int i = 0; i < 150; i++) {
        pid_t c = fork();
        if (c == 0) {
            execl("/usr/bin/true", "true", (char *)0);
            _exit(127);
        }
        int st;
        waitpid(c, &st, 0);
        n += st == 0;
    }
    printf("%d\n", n);
    return 0;
}
