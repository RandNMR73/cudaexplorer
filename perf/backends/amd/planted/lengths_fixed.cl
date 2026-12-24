kernel void lengths(global float *restrict y, global const float *restrict x) {
  uint i = get_global_id(0);
  float s = x[i];
  for (int k = 0; k < 128; k++) s = native_sqrt(s * s + 1.0f) - 0.5f;
  y[i] = s;
}
