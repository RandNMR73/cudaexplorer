// The writer holds the journal's lock while the disk works. Four readers want the lock for a moment each.
#include <fcntl.h>
#include <pthread.h>
#include <stdio.h>
#include <unistd.h>

static pthread_mutex_t journal = PTHREAD_MUTEX_INITIALIZER;
static int file, done, entries;

static void *writer(void *_) {
    for (int i = 0; i < 40; i++) {
        pthread_mutex_lock(&journal);
        entries++;
        write(file, "entry\n", 6);
        fcntl(file, F_FULLFSYNC);
        pthread_mutex_unlock(&journal);
        usleep(1500);
    }
    __atomic_store_n(&done, 1, __ATOMIC_SEQ_CST);
    return 0;
}
static void *reader(void *seen) {
    while (!__atomic_load_n(&done, __ATOMIC_SEQ_CST)) {
        pthread_mutex_lock(&journal);
        *(int *)seen += entries;
        pthread_mutex_unlock(&journal);
        usleep(1000);
    }
    return 0;
}
int main(void) {
    char path[] = "/tmp/planted.XXXXXX";
    file = mkstemp(path);
    unlink(path);
    pthread_t t[5];
    int seen[5] = {0};
    pthread_create(&t[0], 0, writer, 0);
    for (int i = 1; i < 5; i++) pthread_create(&t[i], 0, reader, &seen[i]);
    for (int i = 0; i < 5; i++) pthread_join(t[i], 0);
    printf("%d\n", seen[1]);
}
