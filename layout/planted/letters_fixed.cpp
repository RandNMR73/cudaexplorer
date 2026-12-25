// Four threads each count letters into a slot of their own. Each slot has lines of its own.
#include <cstdio>
#include <thread>
#include <vector>
struct alignas(128) Slot { long vowels = 0, others = 0; };
constexpr int kThreads = 4, kLetters = 600000;
static void count(std::vector<Slot>& slots, int me) {
  unsigned s = 77 + me;
  for (int i = 0; i < kLetters; i++) {
    s = s * 1664525u + 1013904223u;
    volatile long* p = (s >> 27) < 5 ? &slots[me].vowels : &slots[me].others;
    *p = *p + 1;
  }
}
int main() {
  std::vector<Slot> slots(kThreads);
  std::vector<std::thread> threads;
  for (int i = 0; i < kThreads; i++) threads.emplace_back(count, std::ref(slots), i);
  for (auto& t : threads) t.join();
  long all = 0;
  for (auto& s : slots) all += s.vowels + s.others;
  std::printf("%ld\n", all);
}
