// Measures the caches and TLBs of one NVIDIA GPU with one lane that follows a ring, and the bandwidth of each level with all of them. Each line of output is
//   C curve series x unit lowest median highest       one point of a curve, 5 times
//   M name unit lowest median highest                 one number
// It never asks for a serial number or a UUID. gpu/measure.py runs it and writes the measured part of chips/ID.json.
#include <algorithm>
#include <chrono>
#include <cstdio>
#include <numeric>
#include <random>
#include <tuple>
#include <vector>

typedef unsigned long long u64;
const int TIMES = 5;
long long* host;
long long* card;
u64* where;             // on the card: the places of a ring, in the order they are visited

void say(const char* kind, const char* name, std::vector<double> v) {
  std::sort(v.begin(), v.end());
  printf("%s\t%s\t%.6g\t%.6g\t%.6g\n", kind, name, v.front(), v[v.size() / 2], v.back());
  fflush(stdout);
}

template <class F> std::vector<double> cycles(double steps, F f) {
  std::vector<double> v;
  for (int i = 0; i < TIMES + 1; i++) {
    f();
    cudaMemcpy(host, card, 32, cudaMemcpyDeviceToHost);
    if (i) v.push_back(host[0] / steps);
  }
  return v;
}

__global__ void place(u64* ring, const u64* at, int n) {
  int i = blockIdx.x * blockDim.x + threadIdx.x;
  if (i < n) ring[at[i]] = at[(i + 1) % n];
}

__global__ void chase(const u64* ring, u64 at, int warm, int steps, volatile long long* out) {
  for (int i = 0; i < warm; i++) at = ring[at];
  if (at == ~0ull) out[2] = 1;
  long long a = clock64();
  for (int i = 0; i < steps; i++) at = ring[at];
  if (at == ~0ull) out[2] = 1;
  out[0] = clock64() - a;
  out[1] = at;
}

// One load, then a second one `d` words further, timed alone. A new launch starts with an empty L1.
__global__ void pair(const u64* x, int d, volatile long long* out) {
  u64 v = x[0];
  if (v == ~0ull) out[2] = 1;
  long long a = clock64();
  u64 w = x[d + (v == ~0ull)];
  if (w == ~0ull) out[2] = 1;
  out[0] = clock64() - a;
}

// Loads a line or not, stores to its second word, waits for other loads to pass, then times a load of its third word. Only the same 32 bytes are touched.
__global__ void stored(u64* x, const u64* other, int loaded, int store, volatile long long* out) {
  u64 v = loaded ? x[0] : 0;
  if (v == ~0ull) out[2] = 1;
  if (store) x[1] = v + 1;
  u64 at = 0;
  for (int i = 0; i < 64; i++) at = other[at];        // some 17,000 cycles, in L2
  if (at == ~0ull) out[2] = 1;
  long long a = clock64();
  u64 w = x[2 + (at == ~0ull)];
  if (w == ~0ull) out[2] = 1;
  out[0] = clock64() - a;
}

__constant__ unsigned table[16384];
__global__ void chase_constant(int warm, int steps, volatile long long* out) {
  unsigned at = 0;
  for (int i = 0; i < warm; i++) at = table[at];
  if (at == ~0u) out[2] = 1;
  long long a = clock64();
  for (int i = 0; i < steps; i++) at = table[at];
  if (at == ~0u) out[2] = 1;
  out[0] = clock64() - a;
}

template <int N> __device__ __forceinline__ float straight(float x, float y) {
  if constexpr (N == 1) return fmaf(x, y, y);
  else return straight<N - N / 2>(straight<N / 2>(x, y), y);
}

// The same N instructions four times to fetch them and eight times to time them.
template <int N> __global__ void code(float y, volatile long long* out) {
  float x = y;
  long long a = 0;
  for (int i = 0; i < 12; i++) {
    if (i == 4) a = clock64();
    x = straight<N>(x, y);
    if (x == 12345.0f) out[2] = 1;
  }
  out[0] = clock64() - a;
}

__global__ void nothing_but_l1(const float4* x, int rounds, float* out) {        // each SM's lanes read the same small part again and again
  float4 s = {0, 0, 0, 0};
  for (int r = 0; r < rounds; r++) {
    float4 v = x[(threadIdx.x + r * 32) % 1024], w = x[(threadIdx.x + r * 32 + 512) % 1024];
    s.x += v.x + w.x; s.y += v.y + w.y; s.z += v.z + w.z; s.w += v.w + w.w;
  }
  if (s.x + s.y + s.z + s.w == 12345.0f) out[0] = 1;
}

__global__ void nothing_but_shared(int rounds, float* out) {
  __shared__ float4 x[1024];
  x[threadIdx.x] = {0, 0, 0, 0};
  __syncthreads();
  float4 s = {0, 0, 0, 0};
  for (int r = 0; r < rounds; r++) {
    float4 v = x[(threadIdx.x + r * 32) % 1024], w = x[(threadIdx.x + r * 32 + 512) % 1024];
    s.x += v.x + w.x; s.y += v.y + w.y; s.z += v.z + w.z; s.w += v.w + w.w;
  }
  if (s.x + s.y + s.z + s.w == 12345.0f) out[0] = 1;
}

__global__ void sweep(const float4* x, size_t n, float* out) {
  float4 s = {0, 0, 0, 0};
  size_t all = (size_t)gridDim.x * blockDim.x;
  for (size_t i = (size_t)blockIdx.x * blockDim.x + threadIdx.x; i < n; i += all) s.x += x[i].x + x[i].w;
  if (s.x == 12345.0f) out[0] = 1;
}

std::mt19937_64 rng(1);

// Rings through n places, `stride` bytes apart, in random order: cycles a load after the ring was walked twice.
std::vector<double> ring(u64* x, size_t n, size_t stride, int shared = 0, size_t spread = 0, bool brief = false) {
  std::vector<u64> at(n);
  for (size_t i = 0; i < n; i++) at[i] = (i * stride + (spread ? rng() % spread * 128 : 0)) / 8;
  std::shuffle(at.begin(), at.end(), rng);
  cudaMemcpy(where, at.data(), n * 8, cudaMemcpyHostToDevice);
  place<<<(n + 255) / 256, 256>>>(x, where, n);
  int steps = std::max<size_t>(n, 4096 / n * n);
  if (brief) steps = std::min<size_t>(n, 65536);
  return cycles(steps, [&] { chase<<<1, 1, shared>>>(x, at[0], brief ? n : 2 * n, steps, card); });
}

template <int N> void instructions() {
  char x[96];
  snprintf(x, sizeof x, "Time an instruction by code size\tone warp\t%d\tcycles", N * 16);
  say("C", x, cycles(8.0 * N, [&] { code<N><<<1, 1>>>(0.5f, card); }));
}

template <class F> std::vector<double> rate(double amount, F f) {
  std::vector<double> v;
  for (int i = 0; i < TIMES + 1; i++) {
    cudaDeviceSynchronize();
    auto a = std::chrono::steady_clock::now();
    f();
    cudaDeviceSynchronize();
    if (i) v.push_back(amount / std::chrono::duration<double>(std::chrono::steady_clock::now() - a).count());
  }
  return v;
}

int main() {
  cudaDeviceProp p;
  cudaGetDeviceProperties(&p, 0);
  printf("D\tname\t\t%s\n", p.name);
  cudaMallocHost(&host, 64);
  cudaMalloc(&card, 4096);
  cudaMemset(card, 0, 4096);
  cudaMalloc(&where, 32 << 20);
  size_t room, all;
  cudaMemGetInfo(&room, &all);
  size_t most = std::min<size_t>(room - (512u << 20), 20ull << 30) >> 21 << 21;
  u64* x;
  if (cudaMalloc(&x, most)) return printf("no room for %zu bytes\n", most), 1;
  char row[128];
  cudaFuncSetAttribute(chase, cudaFuncAttributeMaxDynamicSharedMemorySize, 96 << 10);

  for (int shared : {0, 32 << 10, 64 << 10, 96 << 10})                     // the first cache, with a part of it taken as shared memory
    for (int kb = 4; kb <= 160; kb += kb < 16 ? 4 : 8) {
      snprintf(row, sizeof row, "First cache, latency by size\t%d KB of shared memory\t%d\tcycles", shared >> 10, kb << 10);
      say("C", row, ring(x, kb * 8, 128, shared));
    }
  for (int stride = 32; stride <= 1 << 20; stride *= 2)                    // places that fit, by how far apart they are: line size, then ways
    for (int n = 2; n <= 4096; n *= 2)
      for (int m : {n, n + n / 2}) {
        if ((size_t)m * stride > most || (n == 2 && m == 3)) continue;
        snprintf(row, sizeof row, "First cache, latency by places\t%d bytes apart\t%d\tcycles", stride, m);
        auto v = ring(x, m, stride);
        say("C", row, v);
        if (*std::min_element(v.begin(), v.end()) > 250) n = 1 << 20;
      }
  auto stay = [&](int stride, int shared) {                                // the most places that all stay
    int lo = 1, hi = 8192;
    while (hi - lo > 1) {
      int mid = (lo + hi) / 2;
      auto v = ring(x, mid, stride, shared);
      std::sort(v.begin(), v.end());
      (v[v.size() / 2] < 44 ? lo : hi) = mid;
    }
    return lo;
  };
  for (int stride = 32; stride <= 1 << 20; stride *= 2) {
    int n = stay(stride, 0);
    printf("C\tFirst cache, places that all stay\tone lane\t%d\tplaces\t%d\t%d\t%d\n", stride, n, n, n);
  }
  for (int kb : {0, 1, 4, 8, 12, 16, 24, 32, 48, 64, 80, 96}) {
    int n = stay(128, kb << 10) * 128;
    printf("C\tFirst cache, bytes that all stay by shared memory\tone lane\t%d\tbytes\t%d\t%d\t%d\n", kb << 10, n, n, n);
  }
  cudaMemset(x, 0, 256u << 20);
  for (int d : {1, 2, 3, 4, 6, 8, 12, 16, 24, 32, 64, 128, 256, 512}) {        // what one miss brings along
    snprintf(row, sizeof row, "Second load after a miss\tfrom L2\t%d\tcycles", d * 8);
    say("C", row, cycles(1, [&] { pair<<<1, 1>>>(x + 4096, d, card); }));
    snprintf(row, sizeof row, "Second load after a miss\tfrom device memory\t%d\tcycles", d * 8);
    int k = 0;
    say("C", row, cycles(1, [&] {
      sweep<<<p.multiProcessorCount * 32, 256>>>((float4*)(x + (64u << 20) / 8), (192u << 20) / 16, (float*)(card + 64));      // pushes the rest out of L2
      pair<<<1, 1>>>(x + 8192 + 65536 * k++, d, card);
    }));
  }
  u64* other = x + (512u << 20) / 8;
  for (auto [name, loaded, store] : {std::tuple{"nothing before it", 0, 0}, {"a load before it", 1, 0}, {"a store before it", 0, 1}, {"a load and a store before it", 1, 1}}) {
    ring(other, 64, 4096);
    snprintf(row, sizeof row, "Load of a line, with %s\tcycles", name);
    int k = 0;
    say("M", row, cycles(1, [&] { stored<<<1, 1>>>(x + 512 * k++, other, loaded, store, card); }));
  }
  for (int stride : {32, 64, 128, 256, 4096})                              // how many places stay in L2, by how far apart they are
    for (int part : {50, 75, 90, 100, 110, 125, 150}) {
      size_t n = (size_t)p.l2CacheSize / std::min(stride, 128) * part / 100;
      snprintf(row, sizeof row, "L2, latency by places\t%d bytes apart\t%zu\tcycles", stride, n);
      say("C", row, ring(x, n, stride, 0, 0, true));
    }

  const int lines = 16384;                                                 // 2 MB of lines, always in L2, over ever more memory
  for (size_t span = 2ull << 20; span <= most; span *= 2)
    for (size_t s : {span, span / 2 * 3}) {
      if (s > most) continue;
      snprintf(row, sizeof row, "Load latency by span\t16384 lines in L2\t%zu\tcycles", s);
      say("C", row, ring(x, lines, s / lines / 128 * 128, 0, s / lines / 128));
    }

  std::vector<unsigned> t(16384);
  for (int bytes = 256; bytes <= 65536; bytes *= 2)
    for (int size : {bytes, bytes / 2 * 3}) {
      if (size > 65536) continue;
      int n = size / 64;
      std::vector<unsigned> order(n);
      std::iota(order.begin(), order.end(), 0u);
      std::shuffle(order.begin() + 1, order.end(), rng);
      for (int i = 0; i < n; i++) t[order[i] * 16] = order[(i + 1) % n] * 16;
      cudaMemcpyToSymbol(table, t.data(), sizeof table);
      int steps = 4096 / n * n;
      snprintf(row, sizeof row, "Constant load latency by size\tone lane\t%d\tcycles", size);
      say("C", row, cycles(steps, [&] { chase_constant<<<1, 1>>>(4 * n, steps, card); }));
    }
  instructions<128>(); instructions<256>(); instructions<512>(); instructions<1024>(); instructions<1536>(); instructions<2048>(); instructions<3072>(); instructions<4096>();
  instructions<6144>(); instructions<8192>(); instructions<12288>(); instructions<16384>();

  int blocks = p.multiProcessorCount * 6, rounds = 100000;
  double bytes = (double)blocks * 256 * rounds * 32;
  say("M", "Read bandwidth from the L1 cache, all SMs\tbytes/s", rate(bytes, [&] { nothing_but_l1<<<blocks, 256>>>((float4*)x, rounds, (float*)(card + 64)); }));
  say("M", "Read bandwidth from shared memory, all SMs\tbytes/s", rate(bytes, [&] { nothing_but_shared<<<blocks, 256>>>(rounds, (float*)(card + 64)); }));
}
