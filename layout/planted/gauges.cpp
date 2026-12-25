// Four threads, each with a gauge of its own in one global array.
#include <array>
#include <atomic>
#include <cstdio>
#include <thread>
struct Gauge { std::atomic<long> hits; long limit; };
std::array<Gauge, 4> gauges;
int main() {
  std::thread threads[4];
  for (int t = 0; t < 4; t++) threads[t] = std::thread([t] { for (int i = 0; i < 800000; i++) gauges[t].hits.fetch_add(1, std::memory_order_relaxed); });
  for (auto& t : threads) t.join();
  long all = 0;
  for (auto& g : gauges) all += g.hits;
  std::printf("%ld\n", all);
}
