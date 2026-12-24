kernel void triangle(global float *restrict y, global const float *restrict x) {
  uint i = get_global_id(0), n = get_num_groups(0) * 4u;
  float s = x[i];
  for (uint k = 0; k < n; k++) s = s * 0.99f + 0.5f;
  y[i] = s;
}
