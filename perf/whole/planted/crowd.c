// 48 threads that all compute, on a machine with far fewer cores. Each has a deadline of its own to meet.
#include <pthread.h>
#include <stdio.h>
static void *work(void *arg) {
    unsigned long x = (unsigned long)arg + 1;
    for (long i = 0; i < 120000000; i++)
        x = x * 6364136223846793005ul + 1442695040888963407ul;
    return (void *)x;
}
int main(void) {
    pthread_t t[48];
    unsigned long sum = 0;
    for (long i = 0; i < 48; i++) pthread_create(&t[i], 0, work, (void *)i);
    for (int i = 0; i < 48; i++) {
        void *r;
        pthread_join(t[i], &r);
        sum += (unsigned long)r;
    }
    printf("%lu\n", sum);
    return 0;
}
