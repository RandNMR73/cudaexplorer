"""The forms an AMD GPU kernel takes, for lower/providers.py. amdlower.py makes them."""
from __future__ import annotations

import sys
from pathlib import Path

HERE = str(Path(__file__).resolve().parent)
if HERE not in sys.path:
    sys.path.append(HERE)
import amdcore  # noqa: E402
import amdlower  # noqa: E402

TITLE = "AMD GPU"
SUFFIXES = (".cl", ".hip")
OPTIONS = {"flags": "the compiler's flags, -O3 unless you say", "kernel": "the kernel whose passes to show, the first one unless you say"}
Refused = amdcore.Refused


def ready():
    s = amdcore.status()
    return s["ready"], "" if s["ready"] else "It needs " + s["missing"][0] + "."


def targets(suffix):
    """The usual one first."""
    return {k: f"{c['label']} ({c['family']})" for k, c in sorted(amdcore.CHIPS.items(), key=lambda x: x[0] != "gfx942")}


def lower(path, target, options):
    path = Path(path)
    return amdlower.document(path.read_text(encoding="utf-8"), target, options.get("flags", "-O3"), path.suffix.lower()[1:], options.get("kernel"), path.name)
