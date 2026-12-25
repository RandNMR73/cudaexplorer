"""The flame graph on the program profiler page. perf/flames.py works it out; this hands it over and starts nothing."""
from __future__ import annotations

from profile_run import Refused


def has(cli, k) -> bool:
    return cli.flame_file(k["id"]).is_file()


def files(cli, k) -> list[str]:
    """The person's own files that the graph names, so their lines can be opened."""
    try:
        return list(dict.fromkeys(f for _, f, _, kind in cli.flame_of(k)["frames"] if f and kind == "own")) if has(cli, k) else []
    except cli.Refused:
        return []


def names(x) -> list[str]:
    if x is None:
        return []
    if not isinstance(x, list) or len(x) > 50 or not all(isinstance(n, str) and 0 < len(n) < 5000 for n in x):
        raise Refused("Give names as a list.")
    return x


def data(cli, flames, k, fold=None, hide=None) -> dict:
    """`fold` and `hide`: calls charged to their callers, and functions left out (perf/flame.py: reshaped)."""
    try:
        return flames.read(k, names(fold), names(hide))
    except cli.Refused as err:
        raise Refused(str(err).split(" Whole programs")[0]) from None


def change(cli, flames, a, b, width, fold=None, hide=None) -> dict:
    """One amount in two answers, the older first."""
    a, b = sorted((a, b), key=lambda k: k["when"])
    if not isinstance(width, str):
        raise Refused("Name an amount.")
    try:
        fold, hide = names(fold), names(hide)
        got = flames.changed(b, flames.read(b, fold, hide), a, width, fold=fold, hide=hide)
    except cli.Refused as err:
        raise Refused(str(err)) from None
    return {**got["difference"], "a": a["id"], "b": b["id"], "said": got["notes"][0].split(" `sure`")[0]}
