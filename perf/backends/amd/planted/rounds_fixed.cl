__attribute__((reqd_work_group_size(256, 1, 1)))
kernel void rounds(global float *restrict y, global const float *restrict x) {
  local float a[256];
  uint l = get_local_id(0);
  a[l] = x[get_global_id(0)];
  barrier(CLK_LOCAL_MEM_FENCE);
  y[get_global_id(0)] = a[(l + 256) & 255];
}
