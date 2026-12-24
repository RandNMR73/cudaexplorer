"""One thread refreshes a cache while it holds the lock; the main thread needs the lock for each look-up."""
import sys
import threading
import urllib.request

lock = threading.Lock()
cache = {"n": 0}
ready = threading.Event()


def refresh():
    for _ in range(6):
        with lock:
            ready.set()
            with urllib.request.urlopen("http://127.0.0.1:%s/wait/120" % sys.argv[1]) as answer:
                cache["n"] += len(answer.read())


t = threading.Thread(target=refresh)
t.start()
ready.wait()
with lock:
    seen = cache["n"]
t.join()
print(seen > 0, cache["n"])
