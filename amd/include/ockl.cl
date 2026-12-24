// The work-item functions of AMD's device library that MLIR's GPU dialect calls, from the values the driver leaves behind a kernel's own
// arguments (LLVM's AMDGPU usage guide, code object V5). ROCm links its own; it isn't needed here.
#define HIDDEN(T, at) (*(const __constant T *)((const __constant char *)__builtin_amdgcn_implicitarg_ptr() + (at)))
ulong __ockl_get_num_groups(uint d) { return d < 3 ? HIDDEN(uint, 4 * d) : 1; }
ulong __ockl_get_local_size(uint d) { return d < 3 ? HIDDEN(ushort, 12 + 2 * d) : 1; }
ulong __ockl_get_global_size(uint d) { return d < 3 ? (ulong)HIDDEN(uint, 4 * d) * HIDDEN(ushort, 12 + 2 * d) + HIDDEN(ushort, 18 + 2 * d) : 1; }
