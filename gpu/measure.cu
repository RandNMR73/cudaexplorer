// Measures one NVIDIA GPU: what its driver says it has, how long loads and arithmetic take, and how much it can move. Each line of output is
//   M name unit lowest median highest       measured, 9 times
//   C curve x unit lowest median highest    one point of a curve
//   D name unit value                       what CUDA's driver says
// It never asks for a serial number or a UUID. gpu/measure.py runs it and writes chips/ID.json's measured facts.
#include <algorithm>
#include <chrono>
#include <cstdio>
#include <numeric>
#include <random>
#include <vector>

const int TIMES = 9;

void say(const char* kind, const char* name, const char* unit, std::vector<double> v) {
  std::sort(v.begin(), v.end());
  printf("%s\t%s\t%s\t%.6g\t%.6g\t%.6g\n", kind, name, unit, v.front(), v[v.size() / 2], v.back());
}

// One lane follows a ring in random order, so that each load needs the one before it.
__global__ void chase(const unsigned* ring, int warm, int steps, long long* out) {
  unsigned at = 0;
  for (int i = 0; i < warm; i++) at = ring[at];
  long long a = clock64();
  for (int i = 0; i < steps; i++) at = ring[at];
  out[1] = at;
  __syncwarp();
  if (at != 0xffffffff) out[0] = clock64() - a;
}

__global__ void chase_shared(int steps, long long* out) {
  __shared__ unsigned ring[4096];
  for (int i = 0; i < 4096; i++) ring[i] = (i + 1025) % 4096;
  unsigned at = 0;
  long long a = clock64();
  for (int i = 0; i < steps; i++) at = ring[at];
  out[1] = at;
  if (at != 0xffffffff) out[0] = clock64() - a;
}

__global__ void chase_atomic(unsigned* x, int steps, long long* out) {
  unsigned v = 0;
  long long a = clock64();
  for (int i = 0; i < steps; i++) v = atomicAdd(x + (v & 0), 1 + (v >> 31));
  out[1] = v;
  if (v != 0xffffffff) out[0] = clock64() - a;
}

struct Fma { using T = float; static __device__ T go(T x, T y) { return fmaf(x, y, y); } };
struct Imad { using T = unsigned; static __device__ T go(T x, T y) { return (x ^ y) * y + x; } };
struct Dfma { using T = double; static __device__ T go(T x, T y) { return fma(x, y, y); } };
struct Div { using T = float; static __device__ T go(T x, T y) { return y / x; } };
struct Sqrt { using T = float; static __device__ T go(T x, T y) { return sqrtf(x + y); } };
struct Sin { using T = float; static __device__ T go(T x, T y) { return sinf(x + y); } };

template <class Op, int N> __device__ __forceinline__ typename Op::T chain(typename Op::T x, typename Op::T y) {
  if constexpr (N > 0) return chain<Op, N - 1>(Op::go(x, y), y);
  else return x;
}

// Two lengths of the same chain, so that what surrounds them cancels.
template <class Op> __global__ void depend(typename Op::T y, long long* out, volatile typename Op::T* keep) {
  typename Op::T x = y;
  for (int round = 0; round < 2; round++) {        // the first round fetches the instructions
    __syncthreads();
    long long a = clock64();
    x = chain<Op, 16>(x, y);
    keep[0] = x;
    long long b = clock64();
    x = chain<Op, 80>(x, y);
    keep[1] = x;
    long long c = clock64();
    out[0] = (c - b) - (b - a);
  }
}

__global__ void nothing() {}

__global__ void total(const float4* x, size_t n, int rounds, float* out) {       // every lane reads its own places
  float4 s = {0, 0, 0, 0};
  size_t all = (size_t)gridDim.x * blockDim.x, me = (size_t)blockIdx.x * blockDim.x + threadIdx.x;
  for (int r = 0; r < rounds; r++)
    for (size_t i = (me + r * 4096) % all; i < n; i += all) {
      float4 v = x[i];
      s.x += v.x; s.y += v.y; s.z += v.z; s.w += v.w;
    }
  if (s.x + s.y + s.z + s.w == 12345.0f) out[0] = 1;
}

__global__ void multiply(float y, int rounds, float* out) {       // eight chains a lane, so that the units and not the waits set the pace
  float v[8];
  for (int k = 0; k < 8; k++) v[k] = y + k + threadIdx.x;
  for (int r = 0; r < rounds; r++) {
    v[0] = fmaf(v[0], y, y); v[1] = fmaf(v[1], y, y); v[2] = fmaf(v[2], y, y); v[3] = fmaf(v[3], y, y);
    v[4] = fmaf(v[4], y, y); v[5] = fmaf(v[5], y, y); v[6] = fmaf(v[6], y, y); v[7] = fmaf(v[7], y, y);
  }
  float s = 0;
  for (float x : v) s += x;
  if (s == 12345.0f) out[0] = s;
}

template <class F> std::vector<double> timed(F f) {        // seconds
  std::vector<double> v;
  f();
  cudaDeviceSynchronize();
  for (int i = 0; i < TIMES; i++) {
    auto a = std::chrono::steady_clock::now();
    f();
    cudaDeviceSynchronize();
    v.push_back(std::chrono::duration<double>(std::chrono::steady_clock::now() - a).count());
  }
  return v;
}

std::vector<double> rate(std::vector<double> seconds, double amount) {
  for (double& s : seconds) s = amount / s;
  return seconds;
}

long long* host;
long long* card;
template <class F> std::vector<double> cycles(double steps, F f) {
  std::vector<double> v;
  for (int i = 0; i < TIMES + 1; i++) {
    f();
    cudaMemcpy(host, card, 16, cudaMemcpyDeviceToHost);
    if (i) v.push_back(host[0] / steps);
  }
  return v;
}

template <class Op> void arithmetic(const char* name, typename Op::T y) {
  auto* keep = (typename Op::T*)(card + 4);
  say("M", name, "cycles", cycles(64, [&] { depend<Op><<<1, 1>>>(y, card, keep); }));
}

int main() {
  cudaDeviceProp p;
  cudaGetDeviceProperties(&p, 0);
  int clock = 0, memory_clock = 0;
  cudaDeviceGetAttribute(&clock, cudaDevAttrClockRate, 0);
  cudaDeviceGetAttribute(&memory_clock, cudaDevAttrMemoryClockRate, 0);
  printf("D\tname\t\t%s\n", p.name);
  printf("D\tarchitecture\t\tsm_%d%d\n", p.major, p.minor);
  printf("D\tSMs\t\t%d\nD\tL2 size\tbytes\t%d\nD\tMemory bus\tbits\t%d\nD\tMemory size\tbytes\t%zu\n", p.multiProcessorCount, p.l2CacheSize, p.memoryBusWidth, p.totalGlobalMem);
  printf("D\tHighest clock\tMHz\t%g\nD\tMemory clock\tMHz\t%g\nD\tShared memory a block can have\tbytes\t%zu\n", clock / 1e3, memory_clock / 1e3, (size_t)p.sharedMemPerBlockOptin);
  cudaMallocHost(&host, 64);
  cudaMalloc(&card, 4096);
  cudaMemset(card, 0, 4096);
  float* out = (float*)(card + 16);

  const size_t most = 512u << 20;
  unsigned* ring;
  cudaMalloc(&ring, most);
  std::mt19937 rng(1);
  for (size_t bytes = 16 << 10; bytes <= most; bytes *= 2) {
    for (int half = 0; half < 2; half++) {
      size_t size = half ? bytes / 2 * 3 : bytes, stride = 128 / 4, n = size / 128;
      if (size > most) break;
      std::vector<unsigned> order(n), text(size / 4);
      std::iota(order.begin(), order.end(), 0u);
      std::shuffle(order.begin() + 1, order.end(), rng);
      for (size_t i = 0; i < n; i++) text[order[i] * stride] = order[(i + 1) % n] * stride;
      cudaMemcpy(ring, text.data(), size, cudaMemcpyHostToDevice);
      int warm = std::min<size_t>(n, 1 << 19), steps = 8192;
      auto v = cycles(steps, [&] { chase<<<1, 1>>>(ring, warm, steps, card); });
      std::sort(v.begin(), v.end());
      printf("C\tLoad latency by size\t%zu\tcycles\t%.6g\t%.6g\t%.6g\n", size, v.front(), v[v.size() / 2], v.back());
    }
  }
  say("M", "Shared memory load latency", "cycles", cycles(4096, [&] { chase_shared<<<1, 1>>>(4096, card); }));
  say("M", "Atomic add latency, one lane alone", "cycles", cycles(4096, [&] { chase_atomic<<<1, 1>>>((unsigned*)(card + 32), 4096, card); }));
  arithmetic<Fma>("Dependent multiply-add, 32-bit float", 0.9f);
  arithmetic<Dfma>("Dependent multiply-add, 64-bit float", 0.9);
  arithmetic<Imad>("Dependent xor and multiply-add, 32-bit integer", 7u);
  arithmetic<Div>("Dependent divide, 32-bit float, precise", 0.9f);
  arithmetic<Sqrt>("Dependent add and square root, 32-bit float, precise", 0.9f);
  arithmetic<Sin>("Dependent add and sine, 32-bit float", 0.9f);

  float4* big = (float4*)ring;
  int blocks = p.multiProcessorCount * 32;
  size_t n = most / 16;
  say("M", "Read bandwidth from device memory", "bytes/s", rate(timed([&] { total<<<blocks, 256>>>(big, n, 4, out); }), 4.0 * most));
  size_t small = (16u << 20) / 16;
  say("M", "Read bandwidth from the L2 cache", "bytes/s", rate(timed([&] { total<<<blocks, 256>>>(big, small, 400, out); }), 400.0 * small * 16));
  const int rounds = 20000;
  say("M", "Multiply-adds, 32-bit float", "FLOP/s", rate(timed([&] { multiply<<<blocks, 192>>>(0.5f, rounds, out); }), 2.0 * 8 * rounds * blocks * 192));
  say("M", "Empty launch, started and waited for", "s", timed([&] { nothing<<<1, 1>>>(); }));
  auto many = timed([&] { for (int i = 0; i < 1000; i++) nothing<<<1, 1>>>(); });
  for (double& s : many) s /= 1000;
  say("M", "Empty launch, one after another", "s", many);

  const size_t part = 256u << 20;
  char *pinned, *loose = (char*)malloc(part);
  std::fill(loose, loose + part, 1);
  cudaMallocHost(&pinned, part);
  say("M", "Copy to the card, pinned memory", "bytes/s", rate(timed([&] { cudaMemcpy(ring, pinned, part, cudaMemcpyHostToDevice); }), part));
  say("M", "Copy from the card, pinned memory", "bytes/s", rate(timed([&] { cudaMemcpy(pinned, ring, part, cudaMemcpyDeviceToHost); }), part));
  say("M", "Copy to the card, ordinary memory", "bytes/s", rate(timed([&] { cudaMemcpy(ring, loose, part, cudaMemcpyHostToDevice); }), part));
  say("M", "Copy from the card, ordinary memory", "bytes/s", rate(timed([&] { cudaMemcpy(loose, ring, part, cudaMemcpyDeviceToHost); }), part));
}
