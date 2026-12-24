// Fill an array with pseudo-random numbers, one independent stream per element.
extern "C" __global__ void noise(unsigned* out, unsigned seed, int n) {
    int i = blockIdx.x * blockDim.x + threadIdx.x;
    if (i >= n) return;
    unsigned a = i ^ seed, b = i * 2654435761u, c = seed, d = 1;
    for (int r = 0; r < 256; r++) {
        a += b ^ r; d ^= a; c += d; b ^= c;
        a += b; d ^= a << 7; c += d; b ^= c >> 9;
    }
    out[i] = a ^ b ^ c ^ d;
}
