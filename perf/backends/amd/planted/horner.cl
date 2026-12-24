kernel void horner(global float *restrict y, global const float *restrict x) {
  uint i = get_global_id(0);
  float v = x[i], p = 0.5f;
  for (int k = 0; k < 256; k++) p = p * v + 0.25f;
  y[i] = p;
}
