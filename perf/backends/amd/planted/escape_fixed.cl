kernel void escape(global uint *restrict y, global const uint *restrict steps) {
  uint i = get_global_id(0), v = i;
  uint most = steps[i / 64u & 65535u];
  for (uint k = 0; k < most; k++) v = v * 1664525u + 1013904223u;
  y[i] = v;
}
