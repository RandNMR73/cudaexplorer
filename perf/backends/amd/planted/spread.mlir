// Neighbouring lanes read and write 64 bytes apart, so a wave touches 32 lines of memory for 256 bytes. 1024 items.
gpu.module @kernels {
  gpu.func @spread(%out: memref<65536xf32, 1>, %x: memref<65536xf32, 1>) kernel {
    %at = gpu.global_id x
    %c16 = arith.constant 16 : index
    %c64 = arith.constant 64 : index
    %lane = arith.remui %at, %c64 : index
    %wave = arith.divui %at, %c64 : index
    %far = arith.muli %lane, %c16 : index
    %i = arith.addi %far, %wave : index
    %v = memref.load %x[%i] : memref<65536xf32, 1>
    %w = arith.mulf %v, %v : f32
    memref.store %w, %out[%i] : memref<65536xf32, 1>
    gpu.return
  }
}
