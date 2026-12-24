// Work-items count into 256 bins in local memory, then add them to the global bins.
__attribute__((reqd_work_group_size(256, 1, 1)))
kernel void histogram(global const uint *restrict keys, global uint *restrict bins, uint per_item) {
  local uint mine[256];
  uint me = get_local_id(0), first = get_global_id(0) * per_item;
  mine[me] = 0;
  barrier(CLK_LOCAL_MEM_FENCE);
  for (uint i = 0; i < per_item; i++)
    atomic_inc(&mine[keys[first + i] & 255]);
  barrier(CLK_LOCAL_MEM_FENCE);
  atomic_add(&bins[me], mine[me]);
}
