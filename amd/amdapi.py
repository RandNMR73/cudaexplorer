"""The AMD page's calls, served by cpu/server.py under /amd/api/."""
import collections
import json
import sys
import threading
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.append(str(HERE))
import amdcore  # noqa: E402
import amdlower  # noqa: E402

LOWERED: collections.OrderedDict = collections.OrderedDict()     # the last documents, so going back to one is quick
LOCK = threading.Lock()


def _args(body, *more):
    out = {k: body.get(k, d) for k, d in (("source", ""), ("chip", "gfx942"), ("flags", "-O3"), ("lang", "cl"), *more)}
    if not all(isinstance(v, str) for v in out.values()):
        raise amdcore.Refused("The request isn't one this page makes.")
    return out


def state(_):
    return {"status": amdcore.status(), "chips": amdcore.CHIPS, "langs": amdcore.LANGS, "kinds": amdcore.KINDS,
            "viewer": (HERE.parent / "lower/web/lower.js").is_file(),                # the page every explorer shares for compiler steps
            "examples": [{"id": f.name, "lang": f.suffix[1:], "source": f.read_text()} for f in sorted((HERE / "examples").iterdir()) if f.suffix in (".cl", ".hip")]}


def lower(body):
    args = _args(body, ("kernel", ""), ("name", ""))
    key = json.dumps(args, sort_keys=True)
    with LOCK:
        if key in LOWERED:
            LOWERED.move_to_end(key)
            return LOWERED[key]
    got = amdlower.document(args["source"], args["chip"], args["flags"], args["lang"], args["kernel"] or None, args["name"][:120] or None)
    with LOCK:
        LOWERED[key] = got
        while len(LOWERED) > 4:
            LOWERED.popitem(last=False)
    return got


def isa(_):
    return json.loads((HERE / "isa/facts.json").read_text())


API = {"state": state, "compile": lambda body: amdcore.compile_kernel(**_args(body)), "lower": lower, "isa": isa}
