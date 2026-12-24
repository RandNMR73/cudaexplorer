"""Splits a pure Python calculation over two threads, which can't run at the same time."""
import threading

out = [0, 0]


def count(k):
    n = 0
    for i in range(30_000_000):
        n += i & k
    out[k] = n


ts = [threading.Thread(target=count, args=(k,)) for k in range(2)]
for t in ts:
    t.start()
for t in ts:
    t.join()
print(out)
