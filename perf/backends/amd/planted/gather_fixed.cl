kernel void gather(global float *restrict y, global const float *restrict x, uint mask) {
  uint i = get_global_id(0);
  float s = 0;
  for (uint k = 0; k < 64; k++) s += x[(i + k) & mask];
  y[i] = s;
}
