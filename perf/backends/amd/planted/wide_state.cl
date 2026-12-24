kernel void wide_state(global float *restrict y, global const float *restrict x, uint n) {
  uint me = get_global_id(0);
  float v[96];
  for (uint k = 0; k < 96; k++) v[k] = x[me + k * 4096u];
  for (uint r = 0; r < n; r++) for (uint k = 0; k < 96; k++) v[k] = v[k] * v[(k + 1) % 96] + x[(me + r) * 97u & 0xfffffu];
  float s = 0;
  for (uint k = 0; k < 96; k++) s += v[k] * v[k];
  y[me] = s;
}
