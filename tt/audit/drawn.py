"""The documentation's encoding diagrams, as data.

They are a table in Diagrams/Src/Bits32.py of tenstorrent/tt-isa-documentation, which needs Python 3.10 or later, while the explorer runs on 3.9.
So that file always runs in a Python of its own, the one running this if it is new enough, and only the table comes back.
"""
import functools
import json
import shutil
import subprocess
import sys
from pathlib import Path

NEEDS = (3, 10)
PLACES = ("/opt/homebrew/bin", "/usr/local/bin", "/usr/bin")        # a program started from the Dock has a short PATH
READ = "import json, sys; sys.path.insert(0, sys.argv[1]); import Bits32; print(json.dumps(Bits32.DIAGRAMS))"


class NoDiagrams(RuntimeError):
    """The table can't be read, and the message says what to do."""


def candidates():
    """Every Python here that could be new enough, by name, newest first."""
    names = [f"python3.{n}" for n in range(19, NEEDS[1] - 1, -1)] + ["python3"]
    found = [p for name in names for p in (shutil.which(name), *(f"{d}/{name}" for d in PLACES)) if p and Path(p).exists()]
    return list(dict.fromkeys(found))


def python():
    """A Python of at least NEEDS that starts, or None. A name proves nothing: pyenv leaves names behind for versions it can't run."""
    if sys.version_info[:2] >= NEEDS:
        return sys.executable
    for p in candidates():
        try:
            r = subprocess.run([p, "-I", "-c", f"import sys; sys.exit(sys.version_info[:2] < {NEEDS})"], capture_output=True, timeout=30)
        except (OSError, subprocess.TimeoutExpired):
            continue
        if r.returncode == 0:
            return p
    return None


@functools.lru_cache(maxsize=None)
def diagrams(docs):
    """{name: [[[low bit, width, text, options?], ...], bits, extra width]}"""
    exe = python()
    if exe is None:
        raise NoDiagrams(f"Tenstorrent's encoding diagrams need Python {NEEDS[0]}.{NEEDS[1]} or later. This is {sys.version_info[0]}.{sys.version_info[1]}, and no newer one was found on the PATH or in {', '.join(PLACES)}. "
                         "Install one and run this again. The explorer itself doesn't need it, only this comparison with the documentation.")
    try:
        r = subprocess.run([exe, "-I", "-B", "-c", READ, str(Path(docs) / "Diagrams/Src")], capture_output=True, text=True, timeout=120)
    except (OSError, subprocess.TimeoutExpired) as err:
        raise NoDiagrams(f"{exe} couldn't read Tenstorrent's encoding diagrams: {err}") from err
    if r.returncode:
        raise NoDiagrams(f"{exe} couldn't read Tenstorrent's encoding diagrams: {(r.stderr.strip().splitlines() or ['it gave no reason'])[-1]}")
    return json.loads(r.stdout)
