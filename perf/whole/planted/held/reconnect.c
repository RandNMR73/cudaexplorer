// A new connection for every question, to a server that needs a moment before it talks to a stranger.
#include <arpa/inet.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/socket.h>
#include <unistd.h>
static long ask(int port) {
    int s = socket(AF_INET, SOCK_STREAM, 0);
    struct sockaddr_in to = {.sin_family = AF_INET, .sin_port = htons(port), .sin_addr.s_addr = htonl(INADDR_LOOPBACK)};
    if (connect(s, (struct sockaddr *)&to, sizeof to)) return -1;
    const char *q = "GET /wait/0 HTTP/1.1\r\nHost: x\r\nConnection: close\r\n\r\n";
    write(s, q, strlen(q));
    char got[1024];
    long n = 0, k;
    while ((k = read(s, got, sizeof got)) > 0) n += k;
    close(s);
    return n;
}
int main(int argc, char **argv) {
    long n = 0;
    for (int i = 0; i < 40; i++) n += ask(atoi(argv[1]));
    printf("%ld\n", n);
    return 0;
}
