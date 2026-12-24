// Looks a name up before every step, and the name server is slow. The name server is 127.0.0.1.
#include <arpa/inet.h>
#include <arpa/nameser.h>
#include <resolv.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
int main(int argc, char **argv) {
    struct __res_state r;
    memset(&r, 0, sizeof r);
    res_ninit(&r);
    r.nscount = 1;
    r.nsaddr_list[0].sin_family = AF_INET;
    r.nsaddr_list[0].sin_port = htons(atoi(argv[1]));
    r.nsaddr_list[0].sin_addr.s_addr = htonl(INADDR_LOOPBACK);
    r.options &= ~(RES_DNSRCH | RES_DEFNAMES);
    unsigned char got[512];
    int n = 0;
    for (int i = 0; i < 8; i++) n += res_nquery(&r, "planted.test", ns_c_in, ns_t_a, got, sizeof got) > 0;
    printf("%d\n", n);
    return n != 8;
}
