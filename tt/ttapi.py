"""The Tenstorrent page's calls, served by cpu/server.py under /tt/api/."""
import importlib
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import ttcore  # noqa: E402


def _args(body):
    out = {k: body.get(k, d) for k, d in (("source", ""), ("chip", "bh"), ("flags", "-O2"), ("lang", "c"))}
    if not all(isinstance(v, str) for v in out.values()) or out["lang"] not in ("c", "c++"):
        raise ttcore.Refused("The request isn't one this page makes.")
    return out


def stages(chip):
    """The documented pipeline of one chip, from chips/."""
    return json.loads((HERE.parent / "chips" / f"{ttcore.CHIPS[chip]['label'].lower()}.json").read_text(encoding="utf-8"))["pipeline"]


def state(_):
    return {"stages": {c: stages(c) for c in ttcore.CHIPS}, "status": ttcore.status(), "chips": ttcore.CHIPS, "audit": ttcore.audit(),
            "examples": [{"id": f.stem, "source": f.read_text()} for f in sorted((HERE / "examples").glob("*.c"))]}


def _views():
    """The views of saved reports, loaded on the first call: they need neither ttsim nor a compiler."""
    if str(HERE.parent / "perf") not in sys.path:
        sys.path.append(str(HERE.parent / "perf"))
    import backends
    backends.load("tt")
    return importlib.import_module("perf_backend_tt.views")


def _view(make):
    def call(body):
        views = _views()
        got = {k: body.get(k) for k in ("report", "run")}
        xy = body.get("x"), body.get("y")
        if not isinstance(got["report"], str) or not isinstance(got["run"], (str, type(None))) or not all(v is None or type(v) is int for v in xy):
            raise ttcore.Refused("The request isn't one this page makes.")
        try:
            return make(views, got["report"], got["run"], None if None in xy else xy)
        except (views.logs.BadLog, OSError, UnicodeDecodeError) as err:
            raise ttcore.Refused(str(err)) from err
    return call


def _programs(views, report, _run, _xy):
    trace = report.endswith(".json") or report in views.EXAMPLES and views.EXAMPLES[report][0].endswith(".json")
    return {"programs": [] if trace else views.operations(report) if views._only_memory(report) else views.runs(views.report(report))}


VIEWS = {"reports": lambda _: {"reports": [{"report": k, "what": v[1]} for k, v in _views().EXAMPLES.items()]}, "programs": _view(_programs),
         "grid": _view(lambda v, report, run, _: v.grid(report, run)), "core": _view(lambda v, report, run, xy: v.core(report, run, xy)),
         "noc": _view(lambda v, report, run, _: v.noc(report, run)),
         "memory": _view(lambda v, report, run, _: v.memory(report, run))}
API = {**VIEWS, "state": state, "compile": lambda body: ttcore.compile_kernel(**_args(body)), "run": lambda body: ttcore.run(**_args(body))}
