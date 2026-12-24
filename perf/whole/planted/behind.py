"""Healthy: a slow request runs behind useful work and is ready long before it is needed."""
import hashlib
import sys
import threading
import urllib.request

got = []


def fetch():
    with urllib.request.urlopen("http://127.0.0.1:%s/wait/500" % sys.argv[1]) as answer:
        got.append(answer.read())


t = threading.Thread(target=fetch)
t.start()
block = bytes(64 << 20)
h = hashlib.sha256()
for _ in range(45):
    h.update(block)
t.join()
print(h.hexdigest()[:8], len(got))
