kernel void ratios(global float *restrict y, global const float *restrict x, float scale) {
  uint i = get_global_id(0);
  float v = x[i];
  for (int k = 0; k < 128; k++) v = v / scale + 1.0f / (v + 2.0f);
  y[i] = v;
}
