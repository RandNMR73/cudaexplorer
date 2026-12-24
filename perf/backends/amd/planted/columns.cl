kernel void columns(global float *restrict sum, global const float *restrict m, uint rows, uint width) {
  uint r = get_global_id(0);
  float s = 0;
  for (uint c = 0; c < rows; c++) s += m[c * width * 16u + r * 1021u % width];
  sum[r] = s;
}
