// The same elements with neighbouring lanes side by side.
gpu.module @kernels {
  gpu.func @spread(%out: memref<65536xf32, 1>, %x: memref<65536xf32, 1>) kernel {
    %at = gpu.global_id x
    %v = memref.load %x[%at] : memref<65536xf32, 1>
    %w = arith.mulf %v, %v : f32
    memref.store %w, %out[%at] : memref<65536xf32, 1>
    gpu.return
  }
}
