// 250 small questions on one connection, each asked after the last answer.
#include <arpa/inet.h>
#include <netinet/tcp.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/socket.h>
#include <unistd.h>
int main(int argc, char **argv) {
    int s = socket(AF_INET, SOCK_STREAM, 0), one = 1;
    struct sockaddr_in to = {.sin_family = AF_INET, .sin_port = htons(atoi(argv[1])), .sin_addr.s_addr = htonl(INADDR_LOOPBACK)};
    if (connect(s, (struct sockaddr *)&to, sizeof to)) return perror("connect"), 1;
    setsockopt(s, IPPROTO_TCP, TCP_NODELAY, &one, sizeof one);
    const char *ask = "GET /wait/2 HTTP/1.1\r\nHost: x\r\n\r\n";
    char got[4096];
    long bytes = 0;
    for (int i = 0; i < 250; i++) {
        send(s, ask, strlen(ask), 0);
        ssize_t n = recv(s, got, sizeof got, 0);
        if (n <= 0) return 1;
        bytes += n;
    }
    printf("%ld\n", bytes);
    return 0;
}
