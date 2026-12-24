"""Healthy: compresses and hashes what it made itself; the time goes to C code that does useful work."""
import hashlib
import zlib

data = b"".join(b"%d," % (i * i % 1000003) for i in range(200_000))
size = 0
h = hashlib.sha512()
for level in (6, 6, 6, 9, 9, 9):
    for _ in range(3):
        size += len(zlib.compress(data, level))
        h.update(data * 8)
print(size, h.hexdigest()[:8])
