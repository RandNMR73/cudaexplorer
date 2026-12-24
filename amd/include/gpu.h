/* gpu.h: the parts of OpenCL C and HIP a kernel uses most, made from Clang's own builtins, so that nothing of ROCm is needed.
   The explorer puts it in front of every kernel. Where AMD's device library has more careful code than the hardware's instruction or
   LLVM's expansion of it (exp, log, sin, pow, division of doubles), the instructions here can differ from a ROCm build's. */
#pragma once
#define GPU_FN static __attribute__((always_inline, unused)) GPU_DEVICE

#ifdef __HIP__
#define GPU_DEVICE __attribute__((device))
#define __global__ __attribute__((global))
#define __device__ __attribute__((device))
#define __host__ __attribute__((host))
#define __shared__ __attribute__((shared))
#define __constant__ __attribute__((constant))
#define __forceinline__ __inline__ __attribute__((always_inline))
#define __launch_bounds__(...) __attribute__((launch_bounds(__VA_ARGS__)))
typedef unsigned int uint;
typedef __SIZE_TYPE__ size_t;
#define GPU_CONSTANT
#else
#define GPU_DEVICE
#define GPU_CONSTANT constant
#endif

GPU_FN uint gpu_local_id(uint d) { return d == 0 ? __builtin_amdgcn_workitem_id_x() : d == 1 ? __builtin_amdgcn_workitem_id_y() : d == 2 ? __builtin_amdgcn_workitem_id_z() : 0; }
GPU_FN uint gpu_group_id(uint d) { return d == 0 ? __builtin_amdgcn_workgroup_id_x() : d == 1 ? __builtin_amdgcn_workgroup_id_y() : d == 2 ? __builtin_amdgcn_workgroup_id_z() : 0; }
GPU_FN uint gpu_local_size(uint d) { return d == 0 ? __builtin_amdgcn_workgroup_size_x() : d == 1 ? __builtin_amdgcn_workgroup_size_y() : d == 2 ? __builtin_amdgcn_workgroup_size_z() : 1; }
/* The size of a full group. gpu_local_size is this group's own, which is smaller for the last one when the grid isn't a whole number of groups. */
GPU_FN uint gpu_full_size(uint d) { return d < 3 ? ((const GPU_CONSTANT unsigned short *)__builtin_amdgcn_implicitarg_ptr())[6 + d] : 1; }
GPU_FN uint gpu_global_size(uint d) { return d == 0 ? __builtin_amdgcn_grid_size_x() : d == 1 ? __builtin_amdgcn_grid_size_y() : d == 2 ? __builtin_amdgcn_grid_size_z() : 1; }
GPU_FN void gpu_barrier(void) {
  __builtin_amdgcn_fence(__ATOMIC_RELEASE, "workgroup");
  __builtin_amdgcn_s_barrier();
  __builtin_amdgcn_fence(__ATOMIC_ACQUIRE, "workgroup");
}
#define GPU_ATOMIC(op, p, v, scope) __scoped_atomic_##op(p, v, __ATOMIC_RELAXED, scope)

#ifdef __HIP__
/* ---------------------------------------------------------------- HIP */
#define GPU_DIM(name, call) struct name { \
  __declspec(property(get = get_x)) uint x; __declspec(property(get = get_y)) uint y; __declspec(property(get = get_z)) uint z; \
  __device__ __forceinline__ uint get_x() const { return call(0); } __device__ __forceinline__ uint get_y() const { return call(1); } \
  __device__ __forceinline__ uint get_z() const { return call(2); } }
__device__ __forceinline__ uint gpu_groups(uint d) { return gpu_global_size(d) / gpu_local_size(d); }
GPU_DIM(gpu_thread_idx, gpu_local_id);
GPU_DIM(gpu_block_idx, gpu_group_id);
GPU_DIM(gpu_block_dim, gpu_local_size);
GPU_DIM(gpu_grid_dim, gpu_groups);
extern const __device__ __attribute__((weak)) gpu_thread_idx threadIdx;
extern const __device__ __attribute__((weak)) gpu_block_idx blockIdx;
extern const __device__ __attribute__((weak)) gpu_block_dim blockDim;
extern const __device__ __attribute__((weak)) gpu_grid_dim gridDim;
#define __syncthreads() gpu_barrier()
template <class T> __device__ __forceinline__ T atomicAdd(T *p, T v) { return GPU_ATOMIC(fetch_add, p, v, __MEMORY_SCOPE_DEVICE); }
template <class T> __device__ __forceinline__ T atomicMax(T *p, T v) { return GPU_ATOMIC(fetch_max, p, v, __MEMORY_SCOPE_DEVICE); }
template <class T> __device__ __forceinline__ T atomicMin(T *p, T v) { return GPU_ATOMIC(fetch_min, p, v, __MEMORY_SCOPE_DEVICE); }
template <class T> __device__ __forceinline__ T atomicExch(T *p, T v) { return __scoped_atomic_exchange_n(p, v, __ATOMIC_RELAXED, __MEMORY_SCOPE_DEVICE); }
template <class T> __device__ __forceinline__ T max(T a, T b) { return a > b ? a : b; }
template <class T> __device__ __forceinline__ T min(T a, T b) { return a < b ? a : b; }
#define GPU_ONE(name, call) __device__ __forceinline__ float name##f(float x) { return call(x); } __device__ __forceinline__ float name(float x) { return call(x); } \
  __device__ __forceinline__ double name(double x) { return call(x); }
#define GPU_TWO(name, call) __device__ __forceinline__ float name##f(float x, float y) { return call(x, y); } __device__ __forceinline__ float name(float x, float y) { return call(x, y); } \
  __device__ __forceinline__ double name(double x, double y) { return call(x, y); }
#define GPU_F32(name, call) __device__ __forceinline__ float name##f(float x) { return call(x); } __device__ __forceinline__ float name(float x) { return call(x); }
GPU_ONE(sqrt, __builtin_elementwise_sqrt) GPU_ONE(fabs, __builtin_elementwise_abs) GPU_ONE(floor, __builtin_elementwise_floor) GPU_ONE(ceil, __builtin_elementwise_ceil)
GPU_ONE(trunc, __builtin_elementwise_trunc) GPU_ONE(rint, __builtin_elementwise_rint) GPU_ONE(round, __builtin_elementwise_round)
GPU_TWO(fmin, __builtin_elementwise_minnum) GPU_TWO(fmax, __builtin_elementwise_maxnum) GPU_TWO(copysign, __builtin_elementwise_copysign)
GPU_F32(exp, __builtin_elementwise_exp) GPU_F32(exp2, __builtin_elementwise_exp2) GPU_F32(log, __builtin_elementwise_log) GPU_F32(log2, __builtin_elementwise_log2)
GPU_F32(sin, __builtin_elementwise_sin) GPU_F32(cos, __builtin_elementwise_cos)
__device__ __forceinline__ float powf(float x, float y) { return __builtin_elementwise_exp2(y * __builtin_elementwise_log2(x)); }
__device__ __forceinline__ float fmaf(float a, float b, float c) { return __builtin_elementwise_fma(a, b, c); }
__device__ __forceinline__ double fma(double a, double b, double c) { return __builtin_elementwise_fma(a, b, c); }
__device__ __forceinline__ float rsqrtf(float x) { return __builtin_amdgcn_rsqf(x); }
#undef GPU_ONE
#undef GPU_TWO
#undef GPU_F32
#undef GPU_DIM
#else
/* ---------------------------------------------------------------- OpenCL C. The global offset is taken to be 0. */
#pragma OPENCL EXTENSION cl_khr_fp64 : enable
#pragma OPENCL EXTENSION cl_khr_fp16 : enable
#define get_local_id(d) gpu_local_id(d)
#define get_group_id(d) gpu_group_id(d)
#define get_local_size(d) gpu_local_size(d)
#define get_global_size(d) gpu_global_size(d)
#define get_enqueued_local_size(d) gpu_full_size(d)
#define get_global_id(d) (gpu_group_id(d) * gpu_full_size(d) + gpu_local_id(d))
#define get_num_groups(d) ((gpu_global_size(d) + gpu_full_size(d) - 1) / gpu_full_size(d))
#define barrier(flags) gpu_barrier()
#define work_group_barrier(...) gpu_barrier()
#define atomic_add(p, v) GPU_ATOMIC(fetch_add, p, v, __MEMORY_SCOPE_DEVICE)
#define atomic_sub(p, v) GPU_ATOMIC(fetch_sub, p, v, __MEMORY_SCOPE_DEVICE)
#define atomic_inc(p) GPU_ATOMIC(fetch_add, p, 1, __MEMORY_SCOPE_DEVICE)
#define atomic_max(p, v) GPU_ATOMIC(fetch_max, p, v, __MEMORY_SCOPE_DEVICE)
#define atomic_min(p, v) GPU_ATOMIC(fetch_min, p, v, __MEMORY_SCOPE_DEVICE)
#define atomic_xchg(p, v) __scoped_atomic_exchange_n(p, v, __ATOMIC_RELAXED, __MEMORY_SCOPE_DEVICE)
#define sqrt(x) __builtin_elementwise_sqrt(x)
#define fabs(x) __builtin_elementwise_abs(x)
#define floor(x) __builtin_elementwise_floor(x)
#define ceil(x) __builtin_elementwise_ceil(x)
#define trunc(x) __builtin_elementwise_trunc(x)
#define rint(x) __builtin_elementwise_rint(x)
#define round(x) __builtin_elementwise_round(x)
#define exp(x) __builtin_elementwise_exp(x)
#define exp2(x) __builtin_elementwise_exp2(x)
#define log(x) __builtin_elementwise_log(x)
#define log2(x) __builtin_elementwise_log2(x)
#define sin(x) __builtin_elementwise_sin(x)
#define cos(x) __builtin_elementwise_cos(x)
#define fma(a, b, c) __builtin_elementwise_fma(a, b, c)
#define mad(a, b, c) ((a) * (b) + (c))
#define min(a, b) __builtin_elementwise_min(a, b)
#define max(a, b) __builtin_elementwise_max(a, b)
#define fmin(a, b) __builtin_elementwise_minnum(a, b)
#define fmax(a, b) __builtin_elementwise_maxnum(a, b)
#define native_recip(x) __builtin_amdgcn_rcpf(x)
#define native_rsqrt(x) __builtin_amdgcn_rsqf(x)
#define native_sqrt(x) __builtin_amdgcn_sqrtf(x)
#define popcount(x) __builtin_elementwise_popcount(x)
#endif
