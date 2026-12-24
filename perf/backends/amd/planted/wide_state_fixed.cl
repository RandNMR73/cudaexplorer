kernel void wide_state(global float *restrict y, global const float *restrict x, uint n) {
  uint me = get_global_id(0);
  float v[16], s = 0;
  for (uint part = 0; part < 6; part++) {
    for (uint k = 0; k < 16; k++) v[k] = x[me + (part * 16 + k) * 4096u];
    for (uint r = 0; r < n; r++) for (uint k = 0; k < 16; k++) v[k] = v[k] * v[(k + 1) % 16] + x[(me + r) * 97u & 0xfffffu];
    for (uint k = 0; k < 16; k++) s += v[k] * v[k];
  }
  y[me] = s;
}
