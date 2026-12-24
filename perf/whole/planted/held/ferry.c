// Two processes send one byte back and forth.
#include <stdio.h>
#include <sys/wait.h>
#include <unistd.h>
int main(void) {
    int there[2], back[2];
    if (pipe(there) || pipe(back)) return 1;
    char b = 0;
    if (fork() == 0) {
        close(there[1]);
        while (read(there[0], &b, 1) == 1) { b++; write(back[1], &b, 1); }
        _exit(0);
    }
    close(there[0]);
    for (int i = 0; i < 80000; i++) {
        write(there[1], &b, 1);
        read(back[0], &b, 1);
    }
    close(there[1]);
    wait(0);
    printf("%d\n", b);
    return 0;
}
