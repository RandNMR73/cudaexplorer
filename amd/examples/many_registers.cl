// Sixty-four values are alive at once, so fewer waves fit on each SIMD. Compare the occupancy at 16.
#define LIVE 64
kernel void many_registers(global float *restrict y, global const float *restrict x, uint n) {
  uint me = get_global_id(0);
  float v[LIVE];
  for (uint k = 0; k < LIVE; k++) v[k] = x[me + k * 4096];
  for (uint i = 0; i < n; i++)
    for (uint k = 0; k < LIVE; k++) v[k] = v[k] * v[(k + 1) % LIVE] + 1.0f;
  float s = 0;
  for (uint k = 0; k < LIVE; k++) s += v[k] * v[k];
  y[me] = s;
}
