"""The saved experiments, for the page's tab "What if": which there are, which are about the program shown, and one in full. Nothing here starts a program."""
from __future__ import annotations

from profile_run import Refused

MOST = 200


def listed(gains, kept) -> dict:
    """The newest experiments, and the ids of those on the same command and folder as the answer shown. `changed` marks those made with another version of the program."""
    rows, mine = [], []
    q = kept["request"] if kept else {}
    for k in gains.saved()[:MOST]:
        rows.append({**{x: v for x, v in gains.row_of(k).items() if x != "folder"}, "when": k["when"]})
        if q.get("command") and same(k["request"]["command"], q["command"]) and k["request"]["folder"] == q.get("folder"):
            mine.append({"id": k["id"], "changed": bool(kept.get("file_sha256")) and k["program_sha256"] != kept["file_sha256"]})
    return {"rows": rows, "mine": mine}


def same(experiment, command) -> bool:
    """A sweep's command has {n} or another name where the answer's has a value."""
    return len(experiment) == len(command) and all(a == b or "{" in a for a, b in zip(experiment, command))


def one(gains, ident) -> dict:
    try:
        k = gains.find(ident if isinstance(ident, str) and ident else "?")
    except gains.Refused as err:
        raise Refused(str(err)) from None
    x = k["result"]
    if x.get("over") == "size":
        from whole.scaling import words_of
        x = {**x, "words": {n: words_of(x["fit"][n]) for n in ("instructions", "seconds", "bytes")}}
    return {"id": k["id"], "when": k["when"], "kind": k["kind"], "command": gains.row_of(k)["command"], "result": x}
