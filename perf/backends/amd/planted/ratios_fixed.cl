kernel void ratios(global float *restrict y, global const float *restrict x, float scale) {
  uint i = get_global_id(0);
  float v = x[i], by = 1.0f / scale;
  for (int k = 0; k < 128; k++) v = v * by + native_recip(v + 2.0f);
  y[i] = v;
}
