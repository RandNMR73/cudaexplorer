"""The main thread waits for a queue that a worker fills, and the worker waits for the other machine."""
import queue
import sys
import threading
import urllib.request

q = queue.Queue()


def load():
    for page in range(8):
        with urllib.request.urlopen("http://127.0.0.1:%s/wait/80" % sys.argv[1]) as answer:
            q.put(answer.read())
    q.put(None)


threading.Thread(target=load).start()
n = 0
while True:
    item = q.get()
    if item is None:
        break
    n += len(item)
print(n)
