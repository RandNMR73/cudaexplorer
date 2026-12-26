// Two threads in a line. The first has the hottest line of the program, and still waits for the second: that one does two smaller things for each item.
#include "work.h"
#ifndef FASTER_read
#define FASTER_read 0
#endif
#ifndef FASTER_parse
#define FASTER_parse 0
#endif
#ifndef FASTER_store
#define FASTER_store 0
#endif
enum { ITEMS = 600, ROOM = 4 };
static uint64_t slots[ROOM];
static int filled, in, out;
static pthread_mutex_t lock = PTHREAD_MUTEX_INITIALIZER;
static pthread_cond_t room = PTHREAD_COND_INITIALIZER, some = PTHREAD_COND_INITIALIZER;

__attribute__((noinline)) static uint64_t read_item(uint64_t x) {
    CHAIN(x, STEPS(1000, FASTER_read));                 // LINE read
    return x;
}
__attribute__((noinline)) static uint64_t parse(uint64_t x) {
    CHAIN(x, STEPS(700, FASTER_parse));                 // LINE parse
    return x;
}
__attribute__((noinline)) static uint64_t store(uint64_t x) {
    CHAIN(x, STEPS(600, FASTER_store));                 // LINE store
    return x;
}
static void *reader(void *p) {
    fast_core();
    for (int i = 0; i < ITEMS; i++) {
        uint64_t x = read_item(i);
        pthread_mutex_lock(&lock);
        while (filled == ROOM) pthread_cond_wait(&room, &lock);
        slots[in] = x;
        in = (in + 1) % ROOM;
        filled++;
        pthread_cond_signal(&some);
        pthread_mutex_unlock(&lock);
    }
    return p;
}
int main(void) {
    pthread_t t;
    uint64_t sum = 0;
    fast_core();
    pthread_create(&t, 0, reader, 0);
    for (int i = 0; i < ITEMS; i++) {
        pthread_mutex_lock(&lock);
        while (!filled) pthread_cond_wait(&some, &lock);
        uint64_t x = slots[out];
        out = (out + 1) % ROOM;
        filled--;
        pthread_cond_signal(&room);
        pthread_mutex_unlock(&lock);
        sum += store(parse(x));
    }
    pthread_join(t, 0);
    printf("%llu\n", (unsigned long long)sum);
}
