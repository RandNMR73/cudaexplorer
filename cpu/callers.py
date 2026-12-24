"""Who is on the other end of a connection to this server."""
from __future__ import annotations

import os
import shutil
import subprocess
import sys


def by_this_user(client, server) -> bool:
    """Whether the caller's end of a connection on 127.0.0.1 belongs to this user. 127.0.0.1 is open to every user of the computer."""
    if sys.platform.startswith("linux"):
        with open("/proc/net/tcp") as f:
            rows = [x.split() for x in f.readlines()[1:]]
        return any(r[1] == f"0100007F:{client:04X}" and r[2] == f"0100007F:{server:04X}" and int(r[7]) == os.getuid() for r in rows)
    lsof = shutil.which("lsof", path="/usr/sbin:/usr/bin")
    if not lsof:
        return False
    try:
        got = subprocess.run([lsof, "-nP", "-a", "-u", str(os.getuid()), f"-iTCP@127.0.0.1:{client}", "-Fn"], stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=60).stdout
    except subprocess.TimeoutExpired:
        return False
    return f"n127.0.0.1:{client}->127.0.0.1:{server}" in got.splitlines()
