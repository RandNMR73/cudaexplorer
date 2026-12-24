// Each lane adds a scaled x to y. Two loads, one multiply-add, one store.
__attribute__((reqd_work_group_size(64, 1, 1)))
kernel void saxpy(global float *restrict y, global const float *restrict x, float a) {
  uint i = get_global_id(0);
  y[i] = a * x[i] + y[i];
}
