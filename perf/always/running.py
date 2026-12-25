"""Which recordings are going on. Small and quick, because `explorer.py status` asks it every time."""
from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path


def folder() -> Path:
    return Path(os.environ.get("KERNEL_EXPLORER_HOME", Path.home() / ".cache/kernel-explorer")) / "recordings"


def began(pid) -> str:
    """When a process started, as ps says it: a number that was given to another process since has another start."""
    got = subprocess.run(["ps", "-o", "lstart=", "-p", str(pid)], capture_output=True, text=True, env={"LC_ALL": "C", "PATH": "/bin:/usr/bin"})
    return got.stdout.strip()


def every() -> list:
    """[{id, pid, began, command, folder, since, program, version, alive, stopped}], the oldest first."""
    out = []
    for f in sorted(folder().glob("*/state.json")):
        try:
            s = json.loads(f.read_text(encoding="utf-8"))
            out.append({**s, "alive": bool(s["began"]) and began(s["pid"]) == s["began"], "stopped": (f.parent / "stopped").exists()})
        except (OSError, ValueError, KeyError):
            continue
    return out


def live() -> list:
    return [r for r in every() if r["alive"] and not r["stopped"]]
