"""Starts a tiny program for every item instead of doing the work itself."""
import subprocess

n = 0
for i in range(120):
    n += subprocess.run(["/usr/bin/true"]).returncode == 0
print(n)
