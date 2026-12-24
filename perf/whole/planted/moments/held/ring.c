// Three locks taken in a ring by three threads, one after another: a then b, b then c, c then a.
#include <os/lock.h>
#include <pthread.h>

static os_unfair_lock locks[3] = {OS_UNFAIR_LOCK_INIT, OS_UNFAIR_LOCK_INIT, OS_UNFAIR_LOCK_INIT};
static int n;

static void *both(void *p) {
    long i = (long)p;
    for (int k = 0; k < 100; k++) {
        os_unfair_lock_lock(&locks[i]);
        os_unfair_lock_lock(&locks[(i + 1) % 3]);
        n++;
        os_unfair_lock_unlock(&locks[(i + 1) % 3]);
        os_unfair_lock_unlock(&locks[i]);
    }
    return 0;
}
int main(void) {
    for (long i = 0; i < 3; i++) {
        pthread_t t;
        pthread_create(&t, 0, both, (void *)i);
        pthread_join(t, 0);
    }
    return n != 300;
}
