"""The AMD page's calls, served by cpu/server.py under /amd/api/."""
import collections
import json
import sys
import threading
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.append(str(HERE))
import amdcache  # noqa: E402
import amdcore  # noqa: E402
import amdemu  # noqa: E402
import amdlower  # noqa: E402
import amdpipe  # noqa: E402
import amdtrace  # noqa: E402

LOWERED: collections.OrderedDict = collections.OrderedDict()     # the last documents, so going back to one is quick
LOCK = threading.Lock()
TRACES: collections.OrderedDict = collections.OrderedDict()     # the last runs, written down step by step
RUNNING = threading.Lock()        # one emulator at a time: it uses a core and a few hundred MB


def _args(body, *more):
    out = {k: body.get(k, d) for k, d in (("source", ""), ("chip", "gfx942"), ("flags", "-O3"), ("lang", "cl"), *more)}
    if not all(isinstance(v, str) for v in out.values()):
        raise amdcore.Refused("The request isn't one this page makes.")
    return out


def state(_):
    return {"status": amdcore.status(), "chips": amdcore.CHIPS, "langs": amdcore.LANGS, "kinds": amdcore.KINDS, "needs": amdemu.missing(),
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


def run(body):
    """Run one kernel in the emulator. The numbers are counts; there are no times."""
    args, inputs = _run_args(body)
    return amdemu.answer(_one(lambda: amdemu.run(**args, inputs=inputs)))


def _run_args(body):
    inputs = body.get("inputs") or {}
    if not isinstance(inputs, dict) or len(inputs) > 64 or not all(isinstance(v, (str, int, float)) for v in inputs.values()):
        raise amdcore.Refused("The inputs must be numbers by name.")
    args = _args(body, ("kernel", ""))
    return {**args, "kernel": args["kernel"] or None}, inputs


def _one(work):
    if not RUNNING.acquire(blocking=False):
        raise amdcore.Refused("Another kernel is running in the emulator. Try again when it is done.")
    try:
        return work()
    finally:
        RUNNING.release()


def _trace(body):
    """The run a view is of: a recording on this computer, or the emulator's run of a kernel with these inputs. The last two are kept."""
    path = body.get("recording")
    if path is not None and not (isinstance(path, str) and 0 < len(path) < 4096):
        raise amdcore.Refused("The recording is the path of a folder.")
    args, inputs = (None, None) if path else _run_args(body)
    key = json.dumps([path, args, inputs, amdtrace.changed(path) if path else None, body.get("kernel")], sort_keys=True)
    with LOCK:
        if key in TRACES:
            TRACES.move_to_end(key)
            return TRACES[key]
    got = amdtrace.recorded(path, body.get("kernel") or None) if path else _one(lambda: amdtrace.simulated(amdemu.run(**args, inputs=inputs, trace=(amdtrace.STEPS, amdtrace.ADDRESSES))))
    with LOCK:
        TRACES[key] = got
        while len(TRACES) > 2:
            TRACES.popitem(last=False)
    return got


def _number(body, key, usual=None):
    v = body.get(key, usual)
    if v is not None and (isinstance(v, bool) or not isinstance(v, (int, float))):
        raise amdcore.Refused(f"{key} is a number.")
    return None if v is None else int(v)


def waves(body):
    """Every wave: its counts and path, and a strip to draw."""
    tr = _trace(body)
    out = {**amdtrace.waves(tr), "strip": amdtrace.strip(tr, _number(body, "from", 0), _number(body, "to"), _number(body, "bins", 600))}
    if tr.source == "recorded":                          # the page has no build of it, so it needs the listing too
        out["rows"] = [{k: r[k] for k in ("text", "op", "kind", "line")} for r in tr.rows]
    return out


def wave(body):
    return amdtrace.wave(_trace(body), _number(body, "wave", 0), _number(body, "from", 0), _number(body, "count", 200))


def step(body):
    """Each lane's address at one step."""
    tr, w, n = _trace(body), _number(body, "wave", 0), _number(body, "step", 0)
    if not 0 <= w < len(tr.waves) or not 0 <= n < len(tr.steps[w]):
        raise amdcore.Refused("There is no such step.")
    return {"wave": w, "step": n, "access": amdtrace.access(tr, w, n, full=True)}


def memory(body):
    """The memory map's table and, for a buffer, its picture."""
    tr = _trace(body)
    out, name = amdtrace.accesses(tr), body.get("buffer")
    names = [b["name"] for b in out["buffers"]]
    name = name if name in names else names[0] if names else None
    out["picture"] = amdtrace.picture(tr, name, _number(body, "from"), _number(body, "to"), _number(body, "bins", 400), _number(body, "row")) if name else None
    return out


def cache(body):
    """The run through the chip's caches, in one of the orders."""
    order = body.get("order", amdcache.USUAL)
    if not isinstance(order, str):
        raise amdcore.Refused("The order is a name.")
    tr = _trace(body)
    return _one(lambda: amdcache.document(tr, order))


def issue(body):
    """Which slot and unit each instruction takes. Counted along the emulator's run if the body says `ran`, else each instruction once."""
    args = _args(body, ("kernel", ""))
    kernel = args.pop("kernel") or None
    built = amdcore.compile_kernel(**args)
    if not built["ok"]:
        raise amdcore.Refused("The source has errors.")
    return amdpipe.document(built, *(amdpipe.counted(_trace({k: v for k, v in body.items() if k != "ran"})) if body.get("ran") else (None, None)), function=kernel)


def isa(_):
    return json.loads((HERE / "isa/facts.json").read_text())


API = {"state": state, "compile": lambda body: amdcore.compile_kernel(**_args(body)), "lower": lower, "run": run, "isa": isa, "waves": waves, "wave": wave, "step": step, "memory": memory, "cache": cache, "issue": issue}
