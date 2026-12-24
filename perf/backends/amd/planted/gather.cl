kernel void gather(global float *restrict y, global const float *restrict x, uint mask) {
  uint i = get_global_id(0), at = i * 2654435761u;
  float s = 0;
  for (int k = 0; k < 64; k++) { s += x[at & mask]; at = at * 1664525u + 1013904223u; }
  y[i] = s;
}
