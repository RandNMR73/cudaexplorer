"""Who is on the other end of a connection to this server."""
from __future__ import annotations

import os
import shutil
import subprocess
import sys


WAIT = 10                                   # seconds. On a very busy computer lsof takes long, and a page must not hang on it


def refusal(client, server) -> str | None:
    """Why a caller isn't let in, as a sentence that says what to do, or None when it is this user."""
    mine = by_this_user(client, server)
    if mine is None:
        return "The explorer couldn't check which user of this computer is asking, usually because the computer is very busy. Reload the page, or click again, in a moment."
    return None if mine else "Only the user who started the explorer can use it. Start your own with: python3 explorer.py"


def by_this_user(client, server) -> bool | None:
    """Whether the caller's end of a connection on 127.0.0.1 belongs to this user. 127.0.0.1 is open to every user of the computer.
    None when that can't be found out: then nobody is let in either, but the person is told to try again."""
    if sys.platform.startswith("linux"):
        with open("/proc/net/tcp") as f:
            rows = [x.split() for x in f.readlines()[1:]]
        return any(r[1] == f"0100007F:{client:04X}" and r[2] == f"0100007F:{server:04X}" and int(r[7]) == os.getuid() for r in rows)
    lsof = shutil.which("lsof", path="/usr/sbin:/usr/bin")
    if not lsof:
        return None
    try:
        got = subprocess.run([lsof, "-nP", "-a", "-u", str(os.getuid()), f"-iTCP@127.0.0.1:{client}", "-Fn"], stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=WAIT).stdout
    except (subprocess.TimeoutExpired, OSError):
        return None
    return f"n127.0.0.1:{client}->127.0.0.1:{server}" in got.splitlines()
