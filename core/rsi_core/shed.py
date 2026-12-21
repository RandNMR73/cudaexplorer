"""The studio's load-shedding level: one small file that turns the costly work off in three steps, so that the site
stays up for everyone under a crowd's load (docs/ops/LOAD_SHEDDING.md).

    0  everything on (no file)
    1  no GPU work, and none of the CPU work that only prepares or reads a GPU result
    2  level 1, and no sign-up or sign-in: everyone but the owner works in guest compile mode
    3  level 2, and view only: no compile, assembly or edit

The file is ``<the serve's work directory>/.shed-level`` (KG_HOME/data/kscope/work on a self-hosted install). Its
one line is the level's digit, a space and the epoch second it was set. `cudaexplorer shed N` and the owner console
write it (:func:`write`). The door, KernelScope's serve and the install's KernelBox read it on every request
(:func:`level`), one stat each, so a change holds within a second, with no restart, and through a restart and an
update.

No file is level 0, and so is a file that does not read as a level (not a regular file, other content, a read
error), because this switch only sheds load and must never lock people out by mistake; :func:`state` names such a
file for the operator. A level only takes away: each reader refuses what the level names at its own entry, with
:func:`refusal`'s answer, before any work is queued, and work that already runs finishes within its own caps.
"""
from __future__ import annotations

import os
import stat
import time
from typing import Optional

NAME = ".shed-level"
LEVELS = (0, 1, 2, 3)
#: the ``code`` (and ``stage``) of every refusal a level makes
CODE = "shed"
#: what a refusal asks a client to wait before it tries again
RETRY_AFTER_S = 300
#: for each level above 0: the banner's few words, and the sentence a hover and a refusal add
WORDS = {
    1: ("Busy: GPU runs paused",
        "CUDA Explorer is very busy, so GPU runs, Warp Timeline and profiles are paused. Compiling and the SASS views "
        "still work."),
    2: ("Busy: guest mode only",
        "CUDA Explorer is very busy, so sign-ins and sign-ups are paused and everyone uses guest mode. Accounts and "
        "their kernels are kept."),
    3: ("Busy: view only for now",
        "CUDA Explorer is very busy, so compiling is paused. You can still browse the kernels, their SASS and the ISA."),
}

#: the most bytes a level's file holds: its digit, a space, an epoch second and a newline
_MOST = 64
# a stat key no file has, so a cache that holds it is never taken (None is the key of no file)
_UNSURE = object()
# (path, stat key, level) of the last read, replaced whole, so the threads of a serve need no lock
_cache: tuple = (None, _UNSURE, 0)


def path(workdir) -> str:
    """The level's file in the serve's work directory ``workdir``."""
    return os.path.join(os.fspath(workdir), NAME)


def _key(p: str):
    """The file's stat identity, or None when there is nothing at ``p`` to stat. An atomic write makes a new inode,
    so every write changes it."""
    try:
        st = os.stat(p, follow_symlinks=False)
    except OSError:
        return None
    return (st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns)


def _read(p: str) -> "tuple[Optional[int], Optional[float], Optional[str]]":
    """(level, since, problem) as the file at ``p`` holds them: (0, None, None) for no file, and (None, None, why)
    for anything that is not a level. Opened without following a link and without waiting, so a FIFO never holds a
    request."""
    try:
        fd = os.open(p, os.O_RDONLY | os.O_NONBLOCK | getattr(os, "O_NOFOLLOW", 0))
    except FileNotFoundError:
        return 0, None, None
    except OSError as exc:
        return None, None, f"{p} does not open ({exc.strerror})"
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            return None, None, f"{p} is not a regular file"
        if st.st_size > _MOST:
            return None, None, f"{p} holds more than a level"
        lines = os.read(fd, _MOST).splitlines()
    except OSError as exc:
        return None, None, f"{p} does not read ({exc.strerror})"
    finally:
        os.close(fd)
    # one line: the digit alone, or the digit and an epoch second of at most 12 digits, and nothing else
    words = lines[0].split() if len(lines) == 1 else []
    if (len(words) not in (1, 2) or words[0] not in (b"0", b"1", b"2", b"3")
            or len(words) == 2 and not (words[1].isdigit() and len(words[1]) <= 12)):
        return None, None, f"{p} holds no level from 0 to 3"
    return int(words[0]), float(words[1]) if len(words) == 2 else None, None


def level(p) -> int:
    """The level the file at ``p`` sets, 0 to 3, read again only when the file changed (one stat a call). None, no
    file and a file that is not a level all read as 0."""
    global _cache
    if p is None:
        return 0
    p = os.fspath(p)
    key = _key(p)
    cached_path, cached_key, cached = _cache
    if cached_path == p and cached_key == key:
        return cached
    got, _since, problem = (0, None, None) if key is None else _read(p)
    # kept only for a file that read as a level (or no file) and did not change during the read, so a write in
    # between, and a read that failed or found no level (which an operator may be fixing), is read again next time
    _cache = (p, key if problem is None and _key(p) == key else _UNSURE, got or 0)
    return got or 0


def state(p) -> dict:
    """The file at ``p`` for an operator, read now: ``level`` (as every reader takes it), ``since`` (epoch seconds,
    or None) and ``problem`` (why a file there is not a level, or None)."""
    got, since, problem = _read(os.fspath(p))
    return {"level": got or 0, "since": since, "problem": problem}


def write(p, new_level: int) -> None:
    """Set the level: 1 to 3 writes the file whole (a reader sees the old one or the new one), 0 removes it."""
    if type(new_level) is not int or new_level not in LEVELS:
        raise ValueError(f"a shed level is one of 0, 1, 2 or 3, not {new_level!r}")
    p = os.fspath(p)
    if new_level == 0:
        try:
            os.unlink(p)
        except FileNotFoundError:
            pass
        return
    from .io import atomic_write_text
    # it holds a digit and a time, nothing private, and every reader is the install's own user
    atomic_write_text(p, f"{new_level} {int(time.time())}\n", create_mode=0o644, fsync_dir=True)


def words(lvl: int) -> "dict | None":
    """What a page shows at level ``lvl``: ``{"level", "title" (the banner's words), "text" (the hover's
    sentence)}``, or None at level 0."""
    if lvl not in WORDS:
        return None
    title, text = WORDS[lvl]
    return {"level": lvl, "title": title, "text": text}


def message(lvl: int) -> str:
    """The one-line refusal of level ``lvl``: its banner's words, then its sentence."""
    title, text = WORDS[lvl]
    return f"{title}. {text}"


def refusal(lvl: int) -> dict:
    """The answer to a request that level ``lvl`` refuses, sent with HTTP 503 and ``Retry-After: RETRY_AFTER_S``.
    A page shows ``error`` and never sends the request again by itself."""
    return {"ok": False, "code": CODE, "stage": CODE, "shed": words(lvl), "error": message(lvl),
            "retry_after_s": RETRY_AFTER_S}
