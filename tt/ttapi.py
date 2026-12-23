"""The Tenstorrent page's calls, served by cpu/server.py under /tt/api/."""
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


def state(_):
    return {"status": ttcore.status(), "chips": ttcore.CHIPS, "audit": ttcore.audit(),
            "examples": [{"id": f.stem, "source": f.read_text()} for f in sorted((HERE / "examples").glob("*.c"))]}


API = {"state": state, "compile": lambda body: ttcore.compile_kernel(**_args(body)), "run": lambda body: ttcore.run(**_args(body))}
