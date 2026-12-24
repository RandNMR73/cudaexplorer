// A small non-cryptographic digest of each index.
extern "C" __global__ void digest(unsigned* out, unsigned key, int n) {
    int i = blockIdx.x * blockDim.x + threadIdx.x;
    if (i >= n) return;
    unsigned h = i ^ key, g = ~i;
    for (int r = 0; r < 384; r++) { h = (h ^ (h >> 3)) + g; g = (g ^ (g << 5)) + r; }
    out[i] = h ^ g;
}
