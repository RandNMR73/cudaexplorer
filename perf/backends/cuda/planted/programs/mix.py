"""Mix two sound tracks with a Triton kernel, take after take."""
import torch
import triton
import triton.language as tl


@triton.jit
def mix(a, b, out, n, SIZE: tl.constexpr):
    at = tl.program_id(0) * SIZE + tl.arange(0, SIZE)
    on = at < n
    tl.store(out + at, 0.5 * tl.load(a + at, mask=on) + 0.5 * tl.load(b + at, mask=on), mask=on)


n = 1 << 26
left, right = torch.rand(n), torch.rand(n)
out = torch.empty(n, device="cuda")
for take in range(12):
    a, b = left.cuda(), right.cuda()
    mix[(n // 1024,)](a, b, out, n, SIZE=1024)
torch.cuda.synchronize()
print(float(out[0]))
