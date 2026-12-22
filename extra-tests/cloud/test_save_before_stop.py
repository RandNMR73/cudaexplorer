"""The root deploy.py has a running studio save before it stops or replaces it (save_first), without contacting Modal.
What the studio's answers mean is studio/cloud/deploy.py's check_saved, which test_deploy_settings.py covers."""
import importlib.util
import io
import json
import os
import sys
import urllib.error
from pathlib import Path
from types import SimpleNamespace

import pytest

modal = pytest.importorskip("modal")
ROOT = Path(__file__).resolve().parents[2]
OWNER = "o" * 32


def _load():
    spec = importlib.util.spec_from_file_location("root_deploy", ROOT / "deploy.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _status(jobs=(), **save):
    return {"settings": {"persist_mode": "essentials"}, "settings_rev": 7, "passive": False,
            "hold": {"jobs": {"in_flight": len(jobs), "rows": list(jobs)}},
            "volume": {"save": {"state": "saving", "last_good_at": 100.0, "dirty_since": None, "commit_pending": False,
                                "line": None, **save}}}


def _answer(state, line, jobs=()):
    return {"save": {"state": state, "line": line}, "jobs": {"in_flight": len(jobs), "rows": list(jobs)}}


def _refused(code, why):
    return urllib.error.HTTPError("https://ws--x", code, "", {}, io.BytesIO(json.dumps({"error": why}).encode()))


@pytest.fixture()
def installation(monkeypatch, tmp_path):
    """The root script beside an installation whose studio runs in one container. ``did`` lists what the script did, in
    order; ``running`` holds each web function's containers; ``answers`` maps each studio call to its answers in turn,
    of which the last repeats."""
    root = _load()
    did, running = [], {"Web": 1, "WebNP": 0}
    answers = {"status": [_status()], "save": [_answer("saved", "everything is saved")]}
    conf = tmp_path / "conf"
    conf.mkdir()
    (conf / "cudaexplorer.json").write_text(json.dumps({"app": "cudaexplorer", "studio": {"owner": OWNER}}))

    class WebFunction:
        def __init__(self, name):
            self.name = name

        def get_current_stats(self):
            return SimpleNamespace(num_total_runners=running[self.name])

        def get_web_url(self):
            return f"https://ws--{self.name.lower()}"

    def from_name(app, name, **_):
        assert app == "cudaexplorer"
        if name not in running:
            raise modal.exception.NotFoundError(name)
        return lambda: SimpleNamespace(web=WebFunction(name))

    def urlopen(request, timeout=None):
        name = request.full_url.rsplit("/", 1)[-1]
        assert request.full_url.startswith("https://ws--web/_kg/api/")
        assert request.get_header("Authorization") == "Bearer " + OWNER
        did.append(name)
        got = answers[name].pop(0) if len(answers[name]) > 1 else answers[name][0]
        if isinstance(got, BaseException):
            raise got
        return io.StringIO(json.dumps(got))

    steps = root.studio_steps

    def studio_steps():
        studio = steps()
        monkeypatch.setattr(studio, "SAVE_POLL_S", 0)
        monkeypatch.setattr(studio, "SAVE_WAIT_S", 0)
        monkeypatch.setattr(studio.urllib.request, "urlopen", urlopen)
        return studio

    def submit(*_):
        did.append("deploy")
        raise SystemExit("deployed")
    monkeypatch.setattr(modal.Cls, "from_name", from_name)
    monkeypatch.setattr(root, "studio_steps", studio_steps)
    monkeypatch.setattr(root.account, "check_token", lambda: None)
    monkeypatch.setattr(root, "dedicated_environment", lambda args: conf)
    monkeypatch.setattr(root, "stop_apps", lambda args: did.append("stop"))
    monkeypatch.setattr(root, "snapshot", lambda: ("c" * 40, 1, {}))
    monkeypatch.setattr(root, "published_release", lambda *_: (None, "a test"))
    monkeypatch.setattr(root, "deployment_files", lambda items, **_: items)
    monkeypatch.setattr(root, "snapshot_archives", lambda *_: {})
    monkeypatch.setattr(root, "installer", lambda *_, **__: None)
    monkeypatch.setattr(root.modal, "App", lambda *_, **__: SimpleNamespace(function=lambda **_: lambda f: f))
    monkeypatch.setattr(root, "prepare_storage", lambda env: did.append("storage"))
    monkeypatch.setattr(root, "submit", submit)
    monkeypatch.setenv("MODAL_ENVIRONMENT", "main")          # the script names its own, and this puts the old one back

    def run(*argv):
        """What the command said as it ended, or None when it ended by itself."""
        did.clear()
        monkeypatch.setattr(sys, "argv", ["deploy.py", *argv])
        try:
            root.main()
        except SystemExit as exc:
            return exc.code
    umask = os.umask(0o022)
    os.umask(umask)
    yield SimpleNamespace(root=root, did=did, running=running, answers=answers, conf=conf, run=run)
    os.umask(umask)                                         # main sets 077


ENDS = {"stop": (["stop"], None), "restart": (["storage", "deploy"], "deployed"), "update": (["storage", "deploy"], "deployed")}


def _command(name):
    return [] if name == "update" else [name]


@pytest.mark.parametrize("name", ENDS)
def test_a_running_studio_saves_before_the_first_change(installation, name, capsys):
    acts, code = ENDS[name]
    assert installation.run(*_command(name)) == code
    assert installation.did == ["status", "save", *acts]
    assert "everything is saved" in capsys.readouterr().out


@pytest.mark.parametrize("name", ENDS)
def test_unsaved_work_leaves_the_studio_as_it_is(installation, name):
    installation.answers["save"] = [_answer("unsaved", "3 files (12 KB) are not saved: the Volume is busy")]
    said = installation.run(*_command(name))
    assert installation.did == ["status", "save"], "nothing was stopped, stored or deployed"
    assert "3 files (12 KB) are not saved: the Volume is busy" in said and "--discard-unsaved" in said
    assert ("Nothing was stopped." if name == "stop" else "Nothing was deployed.") in said
    assert "docs/modal.md" in said and "deploy.py tokens" not in said
    assert "keep CUDA Explorer open and in view. The console alone doesn't keep the studio running." in said
    assert "An idle studio saves and then stops at once" in said


def test_a_job_that_still_runs_counts_as_unsaved(installation):
    installation.answers["save"] = [_answer("saved", "everything is saved", jobs=[{"op": "sweep", "name": "k"}])]
    assert "1 job still running (sweep k)" in installation.run("stop") and "stop" not in installation.did


@pytest.mark.parametrize("name", ENDS)
def test_a_studio_older_than_the_save_call_saves_through_its_settings(installation, name):
    """Every release before the save call answers it with 404."""
    acts, code = ENDS[name]
    installation.answers.update(save=[_refused(404, "no such call")], settings=[_status(last_good_at=200.0)])
    assert installation.run(*_command(name)) == code
    assert installation.did == ["status", "save", "settings", *acts]
    installation.answers["settings"] = [_status(state="behind", dirty_since=5.0, line="Saving is behind: disk full")]
    assert "Saving is behind: disk full" in installation.run(*_command(name))
    assert not set(acts) & set(installation.did)


@pytest.mark.parametrize("name", ENDS)
@pytest.mark.parametrize("web", [{"Web": 0, "WebNP": 0}, {}], ids=["scaled-to-zero", "not-deployed"])
def test_a_studio_without_a_container_is_never_asked(installation, name, web):
    """Any request would start it, and it has nothing left to save."""
    acts, code = ENDS[name]
    installation.running.clear()
    installation.running.update(web)
    (installation.conf / "cudaexplorer.json").unlink()
    assert installation.run(*_command(name)) == code and installation.did == acts


@pytest.mark.parametrize("name", ENDS)
def test_a_studio_that_does_not_answer_is_left_alone_unless_told_otherwise(installation, name, capsys):
    acts, code = ENDS[name]
    installation.answers["status"] = [urllib.error.URLError("timed out")]
    said = installation.run(*_command(name))
    assert "it can't be known whether the studio's work is saved" in said and installation.did == ["status"]
    assert installation.run(*_command(name), "--discard-unsaved") == code and installation.did == acts
    assert "what the running studio hasn't saved is lost" in capsys.readouterr().out


def test_without_the_owner_token_it_names_the_command_that_restores_it(installation):
    (installation.conf / "cudaexplorer.json").unlink()
    said = installation.run("stop", "--env", "my-lab")
    assert "no record of the owner token" in said and "uv run deploy.py tokens --env my-lab" in said
    assert installation.did == []


@pytest.mark.parametrize("owner", [OWNER + "\n", "o" * 16 + "\r\n" + "o" * 16, "", None, 7])
def test_a_damaged_owner_token_is_never_sent_or_printed(installation, owner, capsys):
    """The HTTP client refuses a header with a line break, and its error quotes the header."""
    (installation.conf / "cudaexplorer.json").write_text(json.dumps({"studio": {"owner": owner}}))
    said = installation.run("stop")
    assert "no record of the owner token" in said and installation.did == []
    assert "o" * 16 not in said + "".join(capsys.readouterr())


@pytest.mark.parametrize("name", ENDS)
def test_a_refused_owner_token_names_both_ways_out(installation, name):
    """This computer has the old token after a rotation from another one. It has the new one, and the studio the old,
    when a rotation failed before the studio's deploy and ``deploy.py tokens`` then fetched it."""
    installation.answers["status"] = [_refused(401, "the owner token is required")]
    said = installation.run(*_command(name), "--env", "my-lab")
    assert "401: the owner token is required" in said and installation.did == ["status"]
    assert "Run uv run deploy.py tokens --env my-lab, then this command again" in said
    assert "Look in its console under Status, Saving whether everything is saved, and then stop it there" in said
    assert "close its pages" in said and "open and in view" not in said


def test_ctrl_c_during_the_wait_says_that_nothing_changed(installation):
    installation.answers["save"] = [KeyboardInterrupt()]
    said = installation.run("stop")
    assert said.startswith("\nInterrupted. Nothing was stopped. With --discard-unsaved")
    assert "what isn't saved is lost" in said and "stop" not in installation.did
    assert installation.run().startswith("\nInterrupted. Nothing was deployed.") and "storage" not in installation.did


def test_a_new_environment_and_kernelbox_alone_have_no_studio_to_ask(installation, monkeypatch):
    def fresh(args):
        args.new_environment = True
        return installation.conf
    with monkeypatch.context() as patch:
        patch.setattr(installation.root, "dedicated_environment", fresh)
        assert installation.run() == "deployed" and installation.did == ["storage", "deploy"]
    assert installation.run("stop", "--kernelbox-only") is None and installation.did == ["stop"]
    assert installation.run("--kernelbox-only") == "deployed" and installation.did == ["deploy"]


@pytest.mark.parametrize("argv", [["info"], ["check"], ["stop", "--kernelbox-only"]])
def test_discarding_goes_only_with_a_command_that_ends_a_studio(installation, argv, capsys):
    assert installation.run(*argv, "--discard-unsaved") == 2 and installation.did == []
    assert "--discard-unsaved goes with an update, restart or stop" in capsys.readouterr().err
