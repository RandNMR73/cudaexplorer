// The box around a mesh, whose vertices are visited by an index list in no order. Only positions are needed.
#include <algorithm>
#include <cstdint>
#include <cstdio>
#include <vector>
struct Vertex { float position[3]; float normal[3]; float uv[2]; std::uint32_t colour; std::int32_t bones[4]; float weights[4]; };
int main() {
  std::vector<Vertex> vertices(350000);
  std::vector<std::uint32_t> indices(2000000);
  std::uint64_t at = 3;
  for (auto& i : indices) { at = at * 6364136223846793005ull + 1442695040888963407ull; i = (at >> 33) % vertices.size(); }
  for (std::size_t i = 0; i < vertices.size(); i++) vertices[i].position[0] = float(i % 1000);
  float low = 1e9f, high = -1e9f;
  for (auto i : indices) {
    const Vertex& v = vertices[i];
    low = std::min(low, v.position[0] + v.position[1] + v.position[2]);
    high = std::max(high, v.position[0] - v.position[1] - v.position[2]);
  }
  std::printf("%g %g\n", low, high);
}
