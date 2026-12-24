kernel void counter(global uint *restrict total, global const uint *restrict x) {
  uint i = get_global_id(0);
  for (uint k = 0; k < 32; k++) if (x[i + k] & 1u) atomic_add(total, 1u);
}
