// Spreads heat over a square plate, column by column, on one long vector.
#include <cstdio>
#include <vector>
int main() {
  const int n = 1500;
  std::vector<double> plate(n * n, 1.0), next(n * n, 0.0);
  plate[n * n / 2] = 100;
  for (int k = 0; k < 2; k++) {
    for (int x = 1; x < n - 1; x++)
      for (int y = 1; y < n - 1; y++)
        next[y * n + x] = 0.25 * (plate[y * n + x - 1] + plate[y * n + x + 1] + plate[(y - 1) * n + x] + plate[(y + 1) * n + x]);
    plate.swap(next);
  }
  std::printf("%g\n", plate[n * n / 2 + 1]);
}
