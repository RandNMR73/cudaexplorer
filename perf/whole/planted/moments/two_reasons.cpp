// 1,500 requests. One in 150 waits for a lock that the refresher holds for 12 ms. One in 125 rebuilds an index, which is all its own work.
#include "../../../labels/perf_label.h"
#include <atomic>
#include <chrono>
#include <cstdio>
#include <mutex>
#include <thread>

static std::mutex table;
static std::atomic<int> want{0}, have{0};
static double total;

static __attribute__((noinline)) double answer(int n) { double x = 1; for (int i = 0; i < n; i++) x = x * 1.0000001 + 0.5; return x; }
static __attribute__((noinline)) double rebuild_index(int n) { double x = 3; for (int i = 0; i < n; i++) x = x * 1.0000003 + 0.25; return x; }

static void refresher() {
    for (int seen = 0; seen < 10; seen++) {
        while (want.load() == seen) std::this_thread::sleep_for(std::chrono::microseconds(200));
        std::lock_guard<std::mutex> hold(table);
        have.store(seen + 1);
        std::this_thread::sleep_for(std::chrono::milliseconds(12));
    }
}

int main() {
    std::thread other(refresher);
    int turns = 0;
    for (int i = 0; i < 1500; i++) {
        if (i % 150 == 75) {
            want.store(++turns);
            while (have.load() < turns) std::this_thread::yield();
        }
        PERF_SCOPE("request");
        total += answer(200000);
        if (i % 150 == 75) {
            std::lock_guard<std::mutex> hold(table);
            total += 1;
        }
        if (i % 125 == 20) total += rebuild_index(12000000);
    }
    other.join();
    printf("%g\n", total);
}
