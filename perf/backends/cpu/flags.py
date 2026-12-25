"""The flags a file is built with: the ones given, on top of those its project uses, on top of a default.

A project says how it builds each file in compile_commands.json, which CMake, Meson, Ninja and Bear write. Only flags that say what the code means or how to
optimize it are taken (`source.FLAGS_OK`); the rest is named in the answer. Nothing in that file is run.
"""
from __future__ import annotations

import json
import re
import shlex
from pathlib import Path

import source

NAME = "compile_commands.json"
BUILDS = ("", "build", "Build", "out", "builddir", "debug", "release", "build/*", "out/*", "cmake-build-*", "build-*", "build_*")
BIGGEST = 200 << 20
TWO = ("-I", "-D", "-U", "-F", "-isystem", "-iquote", "-include", "-isysroot", "-idirafter")       # may stand apart from what they take, and may be joined to it
PLACES = ("-isystem", "-iquote", "-include", "-isysroot", "-idirafter", "-I", "-F")
SKIP = re.compile(r"-(c|S|E|pipe|v|g\w*|gdwarf-\d|M[DGMP]*|W[\w=+,-]*|w|pedantic|pedantic-errors|fcolor-diagnostics|fdiagnostics[\w=-]*|fansi-escape-codes)")        # change neither the code nor its speed
SKIP_TWO = ("-o", "-MF", "-MT", "-MQ", "-x", "--serialize-diagnostics")


def database(path) -> tuple[Path, list] | None:
    """The nearest compile_commands.json that has this file, else the nearest there is: (its path, its entries, each with an absolute `file` and `directory`).
    flags_of() reads the flags of one entry. None when the project has none."""
    path, other = Path(path).resolve(), None
    for at in path.parents:
        for f in (f for b in BUILDS for f in (sorted(at.glob(f"{b}/{NAME}")) if "*" in b else [at / b / NAME])):
            try:
                if not f.is_file() or f.stat().st_size > BIGGEST:
                    continue
                rows = [place(e, f.parent) for e in json.loads(f.read_text(encoding="utf-8", errors="replace")) if isinstance(e, dict) and isinstance(e.get("file"), str)]
            except (OSError, ValueError, TypeError):
                continue
            if any(same(e["file"], path) for e in rows):
                return f, rows
            other = other or (f, rows)
        if (at / ".git").exists() or at == Path.home():
            break
    return other


def place(entry, folder) -> dict:
    where = folder / str(entry.get("directory") or ".")
    return {**entry, "directory": str(where), "file": str(where / entry["file"])}


def same(a, path) -> bool:
    return Path(a).name == path.name and Path(a).resolve() == path


def flags_of(entry) -> tuple[list, list]:
    """(the flags of one entry that are used here, those left out), places made absolute."""
    words = entry.get("arguments")
    if not isinstance(words, list):
        try:
            words = shlex.split(str(entry.get("command") or ""))
        except ValueError:
            return [], ["all of them: the command has a quote that isn't closed"]
    words = [str(w) for w in words]
    while words and not words[0].startswith("-"):           # the compiler, and a launcher such as ccache before it
        words.pop(0)
    use, out, i = [], [], 0
    while i < len(words):
        w = words[i]
        i += 1
        if w in SKIP_TWO:
            i += 1
        elif w == "-arch":
            out += [f"-arch {x}" for x in words[i:i + 1] if x != "arm64"]
            i += 1
        elif w in TWO:
            use += [w + x for x in words[i:i + 1]]
            i += 1
        elif w.startswith("-") and w != "--" and not SKIP.fullmatch(w):
            use.append(w)
    use = [absolute(w, Path(entry["directory"])) for w in use]
    return [w for w in use if source.allowed(w)], out + [w for w in use if not source.allowed(w)]


def absolute(flag, *folders) -> str:
    """The flag with a place in it made absolute: from the first of these folders that has it, or else the last."""
    head = next((p for p in PLACES if flag.startswith(p)), None)
    if not head or not flag[len(head):] or flag[len(head):].startswith("/"):
        return flag
    rest = Path(flag[len(head):])
    return head + str(next((f / rest for f in folders if (f / rest).exists()), folders[-1] / rest))


def words(given) -> list:
    if not isinstance(given, str):
        return list(given or [])
    try:
        got, out = shlex.split(given), []
    except ValueError:
        raise source.Refused("The flags have a quote that isn't closed.") from None
    while got:
        w = got.pop(0)
        out.append(w + got.pop(0) if w in TWO and got else w)
    return out


def choose(path, given=None) -> tuple[list, list]:
    """(the flags to build this file with, what the answer should say about them)."""
    path, mine, notes = Path(path).resolve(), words(given), []
    mine = [absolute(w, Path.cwd(), path.parent) for w in mine]
    found = database(path)
    entry = found and next((e for e in found[1] if same(e["file"], path)), None)
    if not entry:
        if found:
            notes.append(f"{found[0]} doesn't list {path.name}, so it was built with this tool's own flags. Give others with --flags.")
        return source.check_flags(mine, path), notes
    theirs, left = flags_of(entry)
    notes.append(f"Built with the flags {found[0]} gives for it" + (", and then yours." if mine else "."))
    if left:
        notes.append(f"Left out of the project's flags: {' '.join(left[:8])}{' and more' if len(left) > 8 else ''}.")
    if not any(w.startswith("-O") for w in theirs + mine):
        notes.append("The project's flags ask for no optimization, so -O3 was used here. A build without it is slower for other reasons than the ones named here.")
    elif [w for w in theirs + mine if w.startswith("-O")][-1] == "-O0":
        notes.append("It was built without optimization (-O0), as its flags say. Try --flags=-O3 before changing the code.")
    return source.check_flags(theirs + mine, path, project=True), notes
