"""Finds a function of a program by name, for `why --each NAME --run PROGRAM`: calls.h then times every call of it, without a label and without building the program again."""
from __future__ import annotations

import os
import re
import subprocess
from pathlib import Path

from .names import BASE, Names

HASH = re.compile(r"::h[0-9a-f]{16}$")


class NotFound(Exception):
    pass


def functions(program) -> list:
    """[(offset, plain name, coded name)] of the functions that are in the program itself."""
    try:
        said = subprocess.run(["/usr/bin/nm", "-U", "--arch=arm64", str(program)], capture_output=True, text=True, errors="replace", timeout=120).stdout
    except (OSError, subprocess.TimeoutExpired):
        return []
    rows = [(int(a, 16) - BASE, name) for a, kind, name in re.findall(r"^([0-9a-f]+) ([tT]) (\S+)$", said, re.M)]
    return [r for r in rows if r[0] >= 0]


def plain(names) -> list:
    """C++, Rust and Swift write a function's name in code. In the order given."""
    out = subprocess.run(["/usr/bin/c++filt"], input="\n".join(names) + "\n", capture_output=True, text=True, timeout=120).stdout.splitlines()
    out = out if len(out) == len(names) else list(names)
    swift = [i for i, n in enumerate(names) if re.match(r"_?\$[sS]", n)]
    if swift:
        got = subprocess.run(["/usr/bin/xcrun", "swift-demangle", "-compact"], input="\n".join(names[i] for i in swift) + "\n", capture_output=True, text=True, timeout=120).stdout.splitlines()
        for i, x in zip(swift, got if len(got) == len(swift) else ()):
            out[i] = x
    return [HASH.sub("", n[1:] if n.startswith("_") and not n.startswith("__Z") else n) for n in out]


def matches(name, text) -> bool:
    """`work` is work, work(int), part::work<T>(...) and module.work(...), but not rework or work.inner."""
    text = re.sub(r"^(static |specialized |generic specialization <[^>]*> of )+", "", text)
    return bool(re.search(rf"(^|[ .:]){re.escape(name)}($|[(<])", text)) and not re.search(r"closure #|\.cold|outlined|thunk|GCC_except|merged ", text)


def find(command, name) -> dict:
    """What calls.h needs to know, for the environment of the watched run."""
    program = os.path.realpath(command[0])
    rows = functions(program)
    if not rows:
        raise NotFound(f"{Path(program).name} has no list of its functions, so {name} can't be found in it. Build it without -s, or put a label in the code: docs/PERF_LABELS.md.")
    said = plain([n for _, n in rows])
    got = {at: text for (at, _), text in zip(rows, said) if matches(name, text)}
    if not got:
        raise NotFound(f"There is no function {name} in {Path(program).name}. The compiler may have put it inside its callers: mark it noinline, or put a label in it (docs/PERF_LABELS.md). "
                       "A function in a library, or in Python, can't be timed this way: a label can.")
    if len(got) > 1:
        raise NotFound(f"{name} is {len(got)} functions in {Path(program).name}. Name one in full: {'; '.join(sorted(set(got.values()))[:6])}.")
    (at, text), = got.items()
    where = (Names._atos(program, [at]).get(at) or [("", "", 0)])[-1]
    return {"PERF_WHOLE_EACH": f"{at:x}", "PERF_WHOLE_EACH_NAME": text.split("(")[0].split(" ")[-1] or name, "PERF_WHOLE_EACH_FILE": where[1], "PERF_WHOLE_EACH_LINE": str(where[2]), "PERF_WHOLE_EACH_PROGRAM": program}
