// A 16 by 16 tile of B is copied into local memory once, then every work-item reads its column there.
#define N 16
__attribute__((reqd_work_group_size(N, N, 1)))
kernel void tiled_matmul(global const float *restrict A, global const float *restrict B, global float *restrict C, uint width) {
  local float tile[N * N];
  uint row = get_global_id(1), col = get_global_id(0), r = get_local_id(1), c = get_local_id(0);
  float sum = 0;
  for (uint block = 0; block < width; block += N) {
    tile[r * N + c] = B[(block + r) * width + col];
    barrier(CLK_LOCAL_MEM_FENCE);
    for (uint k = 0; k < N; k++)
      sum += A[row * width + block + k] * tile[k * N + c];
    barrier(CLK_LOCAL_MEM_FENCE);
  }
  C[row * width + col] = sum;
}
