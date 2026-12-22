import io
import json
from types import SimpleNamespace

from studio_deploy import deploy

import pytest


def status(snapshot=None, snapshots=True, np=False, passive=False):
    boot = {"snapshots": snapshots, "total_s": 7.0}
    if snapshot:
        boot["snapshot"] = snapshot
    return {"settings": {"nonpreemptible": np}, "passive": passive,
            "container": {"boot": boot}}


@pytest.fixture()
def fake(monkeypatch):
    calls = {"asked": [], "stops": 0}
    script = []

    listing = {"next": ["c1"]}

    def containers(app):
        out, listing["next"] = listing["next"], []
        return out
    monkeypatch.setattr(deploy, "_containers", containers)

    def run(cmd, **kw):
        if "stop" in cmd:
            calls["stops"] += 1
        return SimpleNamespace(returncode=0, stdout="")

    def urlopen(req, timeout=None):
        calls["asked"].append(req.full_url)
        listing["next"] = ["c1"]               # whoever answered is running now
        return io.StringIO(json.dumps(script.pop(0)))
    monkeypatch.setattr(deploy.urllib.request, "urlopen", urlopen)
    monkeypatch.setattr(deploy.subprocess, "run", run)
    monkeypatch.setattr(deploy, "web_url", lambda a, np=False: "https://ws--app" + ("-np" if np else ""))
    monkeypatch.setattr(deploy, "load_tokens", lambda a: {"owner": "o" * 32})
    monkeypatch.setattr(deploy, "app_name", lambda a: "app")
    monkeypatch.setattr(deploy, "running_web_functions", lambda a: [])      # nothing to save
    for wait in ("CONTAINER_POLL_S", "STOPPED_SETTLE_S", "STATUS_RETRY_S"):
        monkeypatch.setattr(deploy, wait, 0)
    return calls, script


def test_no_snapshots_nothing_to_prime(fake, capsys):
    calls, script = fake
    script += [status(snapshots=False)]
    deploy.cmd_prime(SimpleNamespace())
    assert calls["stops"] == 0 and "nothing to prime" in capsys.readouterr().out


def test_stops_first_then_until_a_restore(fake, capsys):
    calls, script = fake
    script += [status(), status("taken at this start"), status("restored")]
    deploy.cmd_prime(SimpleNamespace())
    out = capsys.readouterr().out
    assert calls["stops"] == 2 and "snapshot restored" in out
    assert all(u.startswith("https://ws--app/") for u in calls["asked"])


def test_the_active_function_is_primed(fake, capsys):
    calls, script = fake
    script += [status(np=True, passive=True), status(np=True, passive=True),
               status("restored", np=True)]
    deploy.cmd_prime(SimpleNamespace())
    assert calls["asked"][-1].startswith("https://ws--app-np/")
    assert "active web function is WebNP" in capsys.readouterr().out


def test_prime_never_stops_a_studio_whose_work_is_not_saved(fake, monkeypatch, capsys):
    calls, script = fake
    monkeypatch.setattr(deploy, "running_web_functions", lambda a: [False])
    monkeypatch.setattr(deploy, "SAVE_WAIT_S", 0)
    answers = [{"state": "saved", "line": "everything is saved"},
               {"state": "unsaved", "line": "1 file (5 bytes) is not saved: Volume busy"}]
    waits = []

    def ask_to_save(a, tok, np, wait_for_jobs):
        waits.append(wait_for_jobs)
        return answers.pop(0)
    monkeypatch.setattr(deploy, "ask_to_save", ask_to_save)
    script += [status(), status("taken at this start"), status("restored")]
    deploy.main(["prime"])                   # it returns, because the installer ends on any exit code but 0
    said = capsys.readouterr().out
    assert "left the studio running" in said and "1 file (5 bytes) is not saved: Volume busy" in said
    assert calls["stops"] == 1, "it is asked again before each stop, and the second one was refused"
    assert waits == [True, True], "people already use the container that prime started, so a job of theirs may run in it"
    calls["stops"] = 0
    script[:] = [status(), status("restored")]
    deploy.cmd_prime(SimpleNamespace(discard_unsaved=True))
    assert calls["stops"] == 1 and "is lost" in capsys.readouterr().out
