"""The translation units of a kernel posted as files (docs/MULTIFILE_PLAN.md, "Several translation units").

A unit is a file nvcc compiles on its own. Linking several is a mode of the kernel, which its version records in
its build block (``link``). A kernel made from the Multi-File Project template links, a copy of one does too, and
every build of a kernel keeps the mode of the version it rebuilds. Every other kernel builds its main file alone,
exactly as before units existed, whatever other .cu files its tree holds: a project@2 tree posts every target's
main, and a saved kernel may hold a .cu it never compiled.

A kernel that links has these units: its main file and every other posted ``.cu`` file that no posted file names
in an ``#include``. Each compiles alone with ``-rdc=true``, and nvlink joins them into the one cubin the page reads
(nvtools.compile_linked). So a ``.cu`` that another file includes stays part of that file's unit.

The include scan is the include guard's (include_guard.operands), resolved as nvcc searches: a quoted name beside
the including file first, then each include directory, or the tree root when the build names none, as the compile's
-I list does. A name found nowhere in the tree is a toolkit or system header. Each file's whole text counts, so a ``.cu`` included only inside ``#if 0`` stays in the
unit that names it.
"""
from __future__ import annotations

import posixpath
from typing import Dict, Iterable, List, Optional, Set

from . import include_guard

#: the directives that read a file into the unit that names it
_INCLUSIONS = ("#include", "#include_next", "#import")


def of(files: Dict[str, str], main: str, include_dirs: Iterable[str] = ()) -> List[str]:
    """The units of ``files`` (``{relpath: text}``, a posted tree) whose main file is ``main``, for a kernel that
    links: the main first, then each other ``.cu`` file that no posted file includes, in path order."""
    paths = {posixpath.normpath(rel) for rel in files}
    bases = [_base(d) for d in include_dirs] or [""]
    named: Set[str] = set()
    for rel, text in files.items():
        if not isinstance(text, str):
            continue
        for _line, keyword, operand in include_guard.operands(text):
            if keyword in _INCLUSIONS and operand:
                found = _found(rel, operand, paths, bases)
                if found is not None:
                    named.add(found)
    others = sorted(rel for rel in files
                    if rel != main and rel.lower().endswith(".cu") and posixpath.normpath(rel) not in named)
    return [main] + others


def _base(include_dir: str) -> str:
    """A tree-relative include directory as a search base, ``""`` for the tree root."""
    d = posixpath.normpath(include_dir.replace("\\", "/"))
    return "" if d == "." else d


def _found(rel: str, operand: str, paths: Set[str], bases: List[str]) -> Optional[str]:
    """The posted file that ``operand`` (``"name"`` or ``<name>``, written in ``rel``) names, at the first base
    nvcc searches that holds it, or None when none does."""
    name = operand[1:-1].replace("\\", "/")
    for base in ([posixpath.dirname(rel)] if operand[0] == '"' else []) + bases:
        path = posixpath.normpath(posixpath.join(base, name))
        if path in paths:
            return path
    return None


def links(build: Optional[dict]) -> bool:
    """Whether the version whose build block is ``build`` links its translation units."""
    return isinstance(build, dict) and build.get("link") is True


def several(units: Optional[List[str]]) -> bool:
    """Whether ``units`` (a list :func:`of` gave, or None for a kernel of one file) holds more than the main."""
    return bool(units) and len(units) > 1


def note(units: List[str]) -> str:
    """The artifact's note on a build of several units."""
    return ("%d translation units (%s): each compiled alone with -rdc=true and linked by nvlink into this cubin, "
            "so a call into another unit is a CALL. A build of several units shows nvcc's own line table, as "
            "verify \"off\" does, because the split into sub-expressions reads one unit."
            % (len(units), ", ".join(units)))


def recorded(build: Optional[dict]) -> List[str]:
    """The units a version's build block records, main first; none for a build that does not link."""
    units = (build or {}).get("units")
    return [u for u in units if isinstance(u, str) and u] if isinstance(units, list) else []


def refusal(build: Optional[dict], what: str) -> Optional[str]:
    """The one sentence an op that instruments the main file alone (``what``: CUDA Trace, the Warp Timeline)
    refuses a kernel with, when its version's build block (``build``) records several units, else None."""
    units = recorded(build)
    if not several(units):
        return None
    return f"{what} works on a kernel of one translation unit, and this one links {len(units)}: {', '.join(units)}."
