"""Three phases by the clock: work, then short naps with a little work between them, then work of another kind."""
import sys
import time

start = time.monotonic()


def load():
    total = 0
    while time.monotonic() - start < 3:
        total += sum(i * i for i in range(2000))
    return total


def serve():
    n = 0
    while time.monotonic() - start < 8:
        time.sleep(0.02)
        n += len(str(n) * 50)
    return n


def save():
    text = ""
    while time.monotonic() - start < 9:
        text = "".join(sorted(str(n) for n in range(2000)))
    return len(text)


load(), serve(), save()
print("done")
sys.exit(3)
