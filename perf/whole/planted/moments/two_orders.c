// `pay` takes accounts and then ledger; `audit` takes them the other way round. They never meet here. `safe_one` and `safe_two` also differ, but under a third lock.
#include <pthread.h>
#include <stdio.h>

static pthread_mutex_t accounts = PTHREAD_MUTEX_INITIALIZER, ledger = PTHREAD_MUTEX_INITIALIZER;
static pthread_mutex_t gate = PTHREAD_MUTEX_INITIALIZER, left = PTHREAD_MUTEX_INITIALIZER, right = PTHREAD_MUTEX_INITIALIZER;
static int n;

static void *pay(void *_) {
    for (int i = 0; i < 500; i++) {
        pthread_mutex_lock(&accounts);
        pthread_mutex_lock(&ledger);
        n++;
        pthread_mutex_unlock(&ledger);
        pthread_mutex_unlock(&accounts);
    }
    return 0;
}
static void *audit(void *_) {
    for (int i = 0; i < 500; i++) {
        pthread_mutex_lock(&ledger);
        pthread_mutex_lock(&accounts);
        n++;
        pthread_mutex_unlock(&accounts);
        pthread_mutex_unlock(&ledger);
    }
    return 0;
}
static void *safe_one(void *_) {
    pthread_mutex_lock(&gate);
    pthread_mutex_lock(&left);
    pthread_mutex_lock(&right);
    n++;
    pthread_mutex_unlock(&right);
    pthread_mutex_unlock(&left);
    pthread_mutex_unlock(&gate);
    return 0;
}
static void *safe_two(void *_) {
    pthread_mutex_lock(&gate);
    pthread_mutex_lock(&right);
    pthread_mutex_lock(&left);
    n++;
    pthread_mutex_unlock(&left);
    pthread_mutex_unlock(&right);
    pthread_mutex_unlock(&gate);
    return 0;
}
int main(void) {
    void *(*f[])(void *) = {pay, audit, safe_one, safe_two};
    for (int i = 0; i < 4; i++) {
        pthread_t t;
        pthread_create(&t, 0, f[i], 0);
        pthread_join(t, 0);
    }
    printf("%d\n", n);
}
