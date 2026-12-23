__attribute__((reqd_work_group_size(256, 1, 1)))
kernel void rounds(global float *restrict y, global const float *restrict x) {
  local float a[256];
  uint l = get_local_id(0);
  float v = x[get_global_id(0)];
  for (int k = 0; k < 256; k++) {
    a[l] = v;
    barrier(CLK_LOCAL_MEM_FENCE);
    v = a[(l + 1) & 255];
    barrier(CLK_LOCAL_MEM_FENCE);
  }
  y[get_global_id(0)] = v;
}
