// `top` waits for lock A, held by `middle`, which waits for lock B, held by `bottom`, which sleeps 20 ms. 15 times.
#include <pthread.h>
#include <stdio.h>
#include <unistd.h>

static pthread_mutex_t A = PTHREAD_MUTEX_INITIALIZER, B = PTHREAD_MUTEX_INITIALIZER;
static int n;

static void *bottom(void *_) {
    pthread_mutex_lock(&B);
    usleep(20000);
    pthread_mutex_unlock(&B);
    return 0;
}
static void *middle(void *_) {
    usleep(4000);
    pthread_mutex_lock(&A);
    pthread_mutex_lock(&B);
    n++;
    pthread_mutex_unlock(&B);
    pthread_mutex_unlock(&A);
    return 0;
}
static void *top(void *_) {
    usleep(8000);
    pthread_mutex_lock(&A);
    n++;
    pthread_mutex_unlock(&A);
    return 0;
}
int main(void) {
    for (int i = 0; i < 15; i++) {
        pthread_t t[3];
        pthread_create(&t[0], 0, bottom, 0);
        pthread_create(&t[1], 0, middle, 0);
        pthread_create(&t[2], 0, top, 0);
        for (int k = 0; k < 3; k++) pthread_join(t[k], 0);
    }
    printf("%d\n", n);
}
