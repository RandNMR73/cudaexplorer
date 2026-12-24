kernel void waves8(global float *restrict y, global const float *restrict x) {
  uint i = get_global_id(0);
  float a = x[i], b = a + 1, c = a + 2, d = a + 3;
  for (int k = 0; k < 200; k++) { a = a * 0.99f + b; b = b * 0.98f + c; c = c * 0.97f + d; d = d * 0.96f + 1.0f; }
  y[i] = a + b + c + d;
}
