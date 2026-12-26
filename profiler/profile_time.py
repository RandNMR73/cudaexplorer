"""The page of programs over time: what the light recorder kept (perf/always). It starts nothing. `time_stop` ends a recording and leaves its program running."""
from __future__ import annotations

from types import SimpleNamespace

from profile_run import Refused

MOST = 24                       # versions side by side
DOTS = 60                       # runs of one version


def calls(cli, over) -> dict:
    def asked(fn):
        def go(body):
            try:
                return fn(body)
            except (cli.Refused, over.S.Refused) as err:
                raise Refused(str(err)) from None
        return go

    def text(body, name) -> str:
        v = body.get(name)
        if not isinstance(v, str) or len(v) > 500:
            raise Refused(f"Name a {name}.")
        return v

    def kept():
        return (over.S.home() / "history.db").is_file()             # looking must not make one

    def state(_):
        out = {"recordings": [{k: r.get(k) for k in ("id", "program", "version", "since")} for r in over.running.live()], "programs": [], "size": 0, "limit": over.S.LIMIT, "start": f"{cli.PROG} record --run COMMAND"}
        if kept():
            with over.S.Store() as store:
                each = {}
                for r in store.series_list():
                    p = each.setdefault(r["program"], {"program": r["program"], "runs": 0, "last": 0})
                    p["runs"] += r["runs"]
                    p["last"] = max(p["last"], r["last"])
                out.update(programs=sorted(each.values(), key=lambda p: -p["last"]), size=store.size(), limit=store.limit)
        return out

    def program(body):
        name = text(body, "program")
        if not kept():
            raise Refused("Nothing is recorded yet.")
        groups = {}
        with over.S.Store() as store:
            for p in store.pieces(program=name, exact=True, limit=5000):
                g = groups.setdefault(p["version"], {"version": p["version"], "runs": set(), "last": 0, "first": p["start"], "points": []})
                g["runs"].add((p["owner"], p["run"]))
                g["last"] = max(g["last"], p["start"])
                if p["facts"].get("complete"):
                    x = {"start": p["start"], "seconds": over.changed.value(p, "time"), "instructions": over.changed.value(p, "instructions")}
                    if x["seconds"] or x["instructions"]:
                        g["points"].append(x)
        if not groups:
            raise Refused(f"Nothing is recorded of {name}.")
        rows = sorted(groups.values(), key=lambda g: g["last"])
        for g in rows:
            g["runs"] = len(g["runs"])
            for k in ("seconds", "instructions"):
                v = sorted(x[k] for x in g["points"] if x[k])
                g[k] = over.changed.statistics.median(v) if v else None
            g["dots"], g["points"] = len(g["points"]), g["points"][-DOTS:]
        return {"program": name, "versions": rows[-MOST:], "more": max(0, len(rows) - MOST)}

    def top(body):
        name, version = text(body, "program"), text(body, "version")
        with over.S.Store() as store:
            rows = store.functions(program=name, version=version, exact=True)
        whole = sum(r["own"] for r in rows) or 1
        return {"functions": [{"name": r["name"], "file": r["file"], "own": r["own"] / whole, "all": min(1.0, r["all"] / whole)} for r in rows[:12]], "samples": max((r["samples"] for r in rows), default=0)}

    def change(body):
        args = SimpleNamespace(ids=[text(body, "a"), text(body, "b")], program=text(body, "program"), version=None, label=[], since=None, until=None, exact=True)
        if not kept():
            raise Refused("Nothing is recorded yet.")
        with over.S.Store() as store:
            d, commits, names, name = over.recorded_change(store, args)
            sides = [over.side(store, x, args)[0] for x in args.ids]
            paths = over.paths_change(store, args, sides)
        return {**d, "said": over.changed.sentence(d, name), "names": names, "commits": commits, "paths": paths}

    def stop(body):
        return {"stopped": [r["id"] for r in over.recorder.stop(text(body, "id") or "none")]}
    out = {f"time_{f.__name__}": asked(f) for f in (state, program, top, change, stop)}
    out["time_stop"].guarded = True
    return out
