"""Three threads of pure Python want the interpreter at once."""
import threading


def busy(n):
    x = 0
    for i in range(n):
        x += i * i
    return x


threads = [threading.Thread(target=busy, args=(6_000_000,)) for _ in range(3)]
for t in threads:
    t.start()
for t in threads:
    t.join()
