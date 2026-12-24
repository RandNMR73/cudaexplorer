"""Fetches a few settings and adds them up. The other side takes 50 ms for each."""
import json
import sys
import urllib.request

total = 0
for page in range(12):
    with urllib.request.urlopen("http://127.0.0.1:%s/wait/50" % sys.argv[1]) as answer:
        total += json.load(answer)["ok"]
print(total)
