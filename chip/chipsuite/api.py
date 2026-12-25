"""The calls of the suite's page (chip/web). Each takes and gives plain JSON. A design is named by its key, so the page can only reach folders that are on the list."""
from __future__ import annotations

from . import Refused, folder, stages

MOST_OUTPUT = 20_000_000


def text(body, name, default=None):
    v = body.get(name, default)
    if not isinstance(v, str) or not v and default is None:
        raise Refused(f"{name} must be text.")
    return v


def design(body) -> folder.Folder:
    key = text(body, "design")
    path = next((p for p in [*folder.listed(), *folder.SHIPPED] if folder.key_of(p) == key), None)
    if not path:
        raise Refused("That design isn't on the list. Open its folder again.")
    return folder.Folder(path)


def designs(_):
    return {"designs": [{"key": f.key, "title": f.title, "path": str(f.path), "shipped": f.shipped, "about": f.settings.get("about", "")} for f in folder.known()]}


def opened(f) -> dict:
    return {"design": f.described(), "stages": [{**s.described(), "result": stages.kept(f, s.id)} for s in stages.every()], "running": stages.running(f)}


def run(body):
    options = body.get("options", {})
    if not isinstance(options, dict):
        raise Refused("options must be an object.")
    ident, d = text(body, "stage"), design(body)
    try:
        return {"job": stages.start(ident, d, options)}
    except Refused as err:                                              # an answer, so that the page can lead to what is asked for
        return {"refused": err.plain, "ask": err.ask}


def save(body):
    was, source = body.get("was"), body.get("text")
    if was is not None and not isinstance(was, str) or not isinstance(source, str):
        raise Refused("save needs text, and was: the hash that came with the file, or null for a new one.")
    f = design(body)
    got = f.save(text(body, "file"), source, was)
    return {**got, "open": opened(folder.Folder(f.path))} if got["saved"] else got


def output(body):
    file = stages.output(design(body), text(body, "stage"), text(body, "file"))
    if file.stat().st_size > MOST_OUTPUT:
        raise Refused(f"{file.name} is over {MOST_OUTPUT // 1_000_000} MB. It is at {file}.")
    return {"text": file.read_text(errors="replace")}


def forget(body):
    folder.forget(design(body).key)
    return designs(body)


API = {"designs": designs, "open": lambda b: opened(design(b)), "read": lambda b: design(b).read(text(b, "file")), "save": save,
       "add": lambda b: opened(folder.add(text(b, "path"))), "create": lambda b: opened(folder.create(text(b, "path"), design({"design": b["like"]}) if b.get("like") else None)), "forget": forget,
       "start": run, "job": lambda b: stages.look(text(b, "job")), "stop": lambda b: stages.stop(text(b, "job")), "output": output}
