import io
import json
import urllib.error
from types import SimpleNamespace

from studio_deploy import deploy

import pytest


def test_values():
    assert deploy._value("true") is True and deploy._value("False") is False
    assert deploy._value("15") == 15 and deploy._value("always-on") == "always-on"


def test_settings_sends_the_revision_it_read(monkeypatch, capsys):
    sent = []

    def urlopen(req, timeout=None):
        if req.data is None:
            return io.StringIO(json.dumps({"settings": {"warm_minutes": 5}, "settings_rev": 7}))
        sent.append(json.loads(req.data))
        return io.StringIO(json.dumps({"settings": {"warm_minutes": 9}, "autoscaler": {}}))
    monkeypatch.setattr(deploy.urllib.request, "urlopen", urlopen)
    monkeypatch.setattr(deploy, "web_url", lambda a, np=False: "https://ws--app")
    monkeypatch.setattr(deploy, "load_tokens", lambda a: {"owner": "o" * 32})
    deploy.cmd_settings(SimpleNamespace(set=["warm_minutes=9", "kbox_router=always-on"]))
    assert sent == [{"warm_minutes": 9, "kbox_router": "always-on", "if_rev": 7}]
    assert '"warm_minutes": 9' in capsys.readouterr().out


def test_settings_says_when_a_memory_request_applies(monkeypatch, capsys):
    note = "the setting (16 GiB) applies at the next update: run the install cell again"

    def urlopen(req, timeout=None):
        if req.data is None:
            return io.StringIO(json.dumps({"settings": {"memory_request_gib": 4}, "settings_rev": 2,
                                           "memory": {"request_gib": 4, "limit_gib": 32, "setting_gib": 4}}))
        return io.StringIO(json.dumps({"settings": {"memory_request_gib": 16}, "autoscaler": {},
                                       "memory": {"request_gib": 4, "setting_gib": 16, "note": note}}))
    monkeypatch.setattr(deploy.urllib.request, "urlopen", urlopen)
    monkeypatch.setattr(deploy, "web_url", lambda a, np=False: "https://ws--app")
    monkeypatch.setattr(deploy, "load_tokens", lambda a: {"owner": "o" * 32})
    deploy.cmd_settings(SimpleNamespace(set=None))
    assert '"request_gib": 4' in capsys.readouterr().out, "the shown settings say the deployed request"
    deploy.cmd_settings(SimpleNamespace(set=["memory_request_gib=16"]))
    assert "note: " + note in capsys.readouterr().out


def test_console_writes_one_static_page(tmp_path):
    deploy.cmd_console(SimpleNamespace(dir=str(tmp_path)))
    assert [p.name for p in tmp_path.iterdir()] == ["index.html"]
    page = (tmp_path / "index.html").read_text()
    assert "connect-src https://*.modal.run" in page and "<script src" not in page


def test_a_refusal_that_is_not_json_is_still_reported(monkeypatch):
    def urlopen(req, timeout=None):
        raise urllib.error.HTTPError(req.full_url, 502, "Bad Gateway", {}, io.BytesIO(b"<html>502</html>"))
    monkeypatch.setattr(deploy.urllib.request, "urlopen", urlopen)
    monkeypatch.setattr(deploy, "web_url", lambda a, np=False: "https://ws--app")
    monkeypatch.setattr(deploy, "load_tokens", lambda a: {"owner": "o" * 32})
    with pytest.raises(SystemExit) as e:
        deploy.cmd_settings(SimpleNamespace(set=None))
    assert "502" in str(e.value) and "<html>502" in str(e.value)


def test_release_posts_what_and_reports_the_results(monkeypatch, capsys):
    calls = []

    def urlopen(req, timeout=None):
        calls.append((req.full_url.rsplit("/", 1)[-1], json.loads(req.data) if req.data else None))
        if req.full_url.endswith("/release"):
            return io.StringIO("{}")
        return io.StringIO(json.dumps({"release": {"done": True, "results": [
            {"what": "router", "result": "stopped", "secs": 3.1}]}}))
    monkeypatch.setattr(deploy.urllib.request, "urlopen", urlopen)
    monkeypatch.setattr(deploy, "web_url", lambda a, np=False: "https://ws--app")
    monkeypatch.setattr(deploy, "load_tokens", lambda a: {"owner": "o" * 32})
    monkeypatch.setattr(deploy, "RELEASE_POLL_S", 0)
    monkeypatch.setattr(deploy, "running_web_functions", lambda a: [])
    with pytest.raises(SystemExit) as e:
        deploy.cmd_release(SimpleNamespace(what="router"))
    assert e.value.code == 0
    assert calls[1] == ("release", {"what": "router"}) and [c[0] for c in calls] == ["status", "release", "status"]
    assert "router: stopped (3.1 s)" in capsys.readouterr().out
    calls.clear()
    deploy.cmd_release(SimpleNamespace(what="all"))
    assert [c[0] for c in calls] == ["status", "release"]          # no status after it: that would start the studio
    assert calls[1][1] == {"what": "all"}


def test_a_release_and_a_switch_go_to_the_web_function_that_holds_the_work(monkeypatch, capsys):
    """The other one's container is passive and refuses both."""
    posts = []

    def urlopen(req, timeout=None):
        np = req.full_url.startswith("https://ws--app-np/")
        if req.data is None:
            return io.StringIO(json.dumps({"passive": not np, "settings": {"nonpreemptible": True}, "settings_rev": 7,
                                           "container": {"retiring": False}, "release": {"done": True, "results": []}}))
        posts.append((np, req.full_url.rsplit("/", 1)[-1], json.loads(req.data)))
        return io.StringIO(json.dumps({"settings": {}}))
    monkeypatch.setattr(deploy.urllib.request, "urlopen", urlopen)
    monkeypatch.setattr(deploy, "web_url", lambda a, np=False: "https://ws--app" + ("-np" if np else ""))
    monkeypatch.setattr(deploy, "load_tokens", lambda a: {"owner": "o" * 32})
    monkeypatch.setattr(deploy, "RELEASE_POLL_S", 0)
    monkeypatch.setattr(deploy, "running_web_functions", lambda a: [False, True])
    with pytest.raises(SystemExit) as e:
        deploy.cmd_release(SimpleNamespace(what="router"))
    assert e.value.code == 0
    capsys.readouterr()
    deploy.cmd_status(SimpleNamespace())
    assert '"passive": false' in capsys.readouterr().out, "the other one knows nothing of a refused stop"
    deploy.cmd_release(SimpleNamespace(what="studio", discard_unsaved=True))
    deploy.cmd_settings(SimpleNamespace(set=["nonpreemptible=false"], discard_unsaved=True))
    monkeypatch.setattr(deploy, "check_saved", lambda a, kept, wait_for_jobs=True: {True: _saved()["save"]})
    deploy.cmd_release(SimpleNamespace(what="studio"))
    assert posts == [(True, "release", {"what": "router"}),
                     (True, "release", {"what": "studio", "discard_unsaved": True}),
                     (True, "settings", {"nonpreemptible": False, "if_rev": 7, "discard_unsaved": True}),
                     (True, "release", {"what": "studio"})]


def test_a_switch_can_be_taken_back_when_the_other_web_function_cannot_start(monkeypatch, capsys):
    posts = []

    def urlopen(req, timeout=None):
        if req.full_url.startswith("https://ws--app-np/"):
            raise urllib.error.URLError("timed out")
        if req.data is None:
            return io.StringIO(json.dumps({"passive": True, "settings": {"nonpreemptible": True}, "settings_rev": 7,
                                           "container": {"retiring": False}}))
        posts.append(json.loads(req.data))
        return io.StringIO(json.dumps({"settings": {}}))
    monkeypatch.setattr(deploy.urllib.request, "urlopen", urlopen)
    monkeypatch.setattr(deploy, "web_url", lambda a, np=False: "https://ws--app" + ("-np" if np else ""))
    monkeypatch.setattr(deploy, "load_tokens", lambda a: {"owner": "o" * 32})
    with pytest.raises(SystemExit, match="doesn't answer: .*timed out"):
        deploy.cmd_settings(SimpleNamespace(set=["nonpreemptible=false"], discard_unsaved=False))
    deploy.cmd_settings(SimpleNamespace(set=["nonpreemptible=false"], discard_unsaved=True))
    assert posts == [{"nonpreemptible": False, "if_rev": 7, "discard_unsaved": True}]


def test_a_discarding_release_needs_no_answer_of_the_studio_that_hangs(monkeypatch):
    """The passive container's answer says already that the other one holds the work."""
    posts = []

    def urlopen(req, timeout=None):
        np = req.full_url.startswith("https://ws--app-np/")
        if req.data is None:
            if np:
                raise urllib.error.URLError("timed out")
            return io.StringIO(json.dumps({"passive": True}))
        posts.append((np, json.loads(req.data)))
        return io.StringIO("{}")
    monkeypatch.setattr(deploy.urllib.request, "urlopen", urlopen)
    monkeypatch.setattr(deploy, "web_url", lambda a, np=False: "https://ws--app" + ("-np" if np else ""))
    monkeypatch.setattr(deploy, "load_tokens", lambda a: {"owner": "o" * 32})
    monkeypatch.setattr(deploy, "running_web_functions", lambda a: [False, True])
    deploy.cmd_release(SimpleNamespace(what="studio", discard_unsaved=True))
    assert posts == [(True, {"what": "studio", "discard_unsaved": True})]


def test_only_a_discarding_release_is_told_of_the_stop_that_asks_nothing(monkeypatch):
    """The others didn't agree to lose anything, and a release of the GPUs doesn't even stop the studio."""
    def no_answer(req, timeout=None):
        raise urllib.error.URLError("timed out")
    monkeypatch.setattr(deploy.urllib.request, "urlopen", no_answer)
    monkeypatch.setattr(deploy, "web_url", lambda a, np=False: "https://ws--app")
    monkeypatch.setattr(deploy, "load_tokens", lambda a: {"owner": "o" * 32})
    monkeypatch.setattr(deploy, "running_web_functions", lambda a: [False, True])
    monkeypatch.setattr(deploy, "check_saved", lambda a, *_, **__: None if a.discard_unsaved else {})
    for what, discard in (("gpus", False), ("router", False), ("all", False), ("studio", True), ("all", True)):
        with pytest.raises(SystemExit) as refused:
            deploy.cmd_release(SimpleNamespace(what=what, discard_unsaved=discard))
        assert str(refused.value).startswith("not released: the studio doesn't answer")
        assert ("--discard-unsaved" in str(refused.value)) is discard


# ---- check_saved: no command stops a studio whose work isn't saved ------------------------------------

RUNNING_WEB_FUNCTIONS = deploy.running_web_functions     # the real one, which the fixture below replaces


def _status(jobs=(), **save):
    return {"settings": {"persist_mode": "essentials"}, "settings_rev": 7, "passive": False,
            "hold": {"jobs": {"in_flight": len(jobs), "rows": list(jobs)}},
            "volume": {"save": {"state": "saving", "last_good_at": 100.0, "dirty_since": None,
                                "commit_pending": False, "line": None, **save}}}


def _saved(jobs=(), state="saved", line="everything is saved", **kw):
    return {"save": {"state": state, "line": line, **kw}, "jobs": {"in_flight": len(jobs), "rows": list(jobs)}}


def _refused(code, why="no such call"):
    return urllib.error.HTTPError("https://ws--app/_kg/api/x", code, "", {},
                                  io.BytesIO(json.dumps({"error": why}).encode()))


@pytest.fixture()
def studio(monkeypatch):
    """A studio with one running container. ``answers`` maps each call to its answers in turn, of which the last
    repeats; ``calls`` is what it was asked."""
    answers, calls = {"status": [_status()], "save": [_saved()]}, []

    def urlopen(req, timeout=None):
        name = req.full_url.rsplit("/", 1)[-1]
        calls.append((name, json.loads(req.data) if req.data else None))
        got = answers[name].pop(0) if len(answers[name]) > 1 else answers[name][0]
        if isinstance(got, Exception):
            raise got
        return io.StringIO(json.dumps(got))
    monkeypatch.setattr(deploy.urllib.request, "urlopen", urlopen)
    monkeypatch.setattr(deploy, "running_web_functions", lambda a: [False])
    monkeypatch.setattr(deploy, "web_url", lambda a, np=False: "https://ws--app")
    monkeypatch.setattr(deploy, "load_tokens", lambda a: {"owner": "o" * 32})
    monkeypatch.setattr(deploy, "SAVE_POLL_S", 0)
    monkeypatch.setattr(deploy, "SAVE_WAIT_S", 0)
    return SimpleNamespace(answers=answers, calls=calls, args=SimpleNamespace(app="kg-s", what="studio"))


def _check(studio, **kw):
    return deploy.check_saved(studio.args, "Nothing was stopped.", **kw)


def _refusal(studio, **kw):
    with pytest.raises(deploy.UnsavedWork) as e:
        _check(studio, **kw)
    said = str(e.value)
    assert said.startswith("kg-s: ") and "Nothing was stopped." in said and "--discard-unsaved" in said
    assert 'docs/modal.md, "Update and recover access"' in said, "it says how to copy the work out"
    return said


def test_a_studio_that_saves_may_be_stopped(studio, capsys):
    assert list(_check(studio)) == [False]
    assert studio.calls == [("status", None), ("save", {})]
    assert "everything is saved" in capsys.readouterr().out


def test_saving_that_the_owner_turned_off_is_named_and_stops_nothing(studio, capsys):
    studio.answers["save"] = [_saved(state="off", line="saving is off, so changes are not kept")]
    assert list(_check(studio)) == [False]
    assert "saving is off" in capsys.readouterr().out


def test_unsaved_work_refuses_and_says_why_and_how_much(studio):
    line = "3 files (12 KB) are not saved: the Volume commit failed: Volume busy"
    studio.answers["save"] = [_saved(state="unsaved", line=line, overtaken=False)]
    assert line in _refusal(studio)
    studio.args.discard_unsaved = True
    studio.calls.clear()
    assert _check(studio) is None and studio.calls == [], "the flag asks nothing"


def test_a_running_job_or_a_newer_edit_is_waited_for(studio, monkeypatch, capsys):
    job, offer = {"op": "ktime", "name": "llama"}, {"op": "tutorial_offer", "name": None}
    studio.answers["save"] = [_saved([job])]
    said = _refusal(studio)
    assert "1 job still running (ktime llama), whose results are not saved yet" in said
    assert list(_check(studio, wait_for_jobs=False)) == [False], "a release waits for its jobs by itself"
    studio.answers["save"] = [_saved([offer])]
    assert list(_check(studio)) == [False], "the next start offers the tutorials again"
    unread = _saved()
    unread["jobs"]["error"] = "URLError: refused"
    studio.answers["save"] = [unread]
    assert "it can't be known whether a job still runs (URLError: refused)" in _refusal(studio)
    monkeypatch.setattr(deploy, "SAVE_WAIT_S", 30)
    studio.answers["save"] = [_saved(state="unsaved", line="1 file (5 bytes) is not saved: the workspace kept "
                                                           "changing", overtaken=True), _saved([job]), _saved()]
    assert list(_check(studio)) == [False] and studio.answers["save"] == [_saved()]
    assert "Asking again for up to 30 s" in capsys.readouterr().out


def test_an_older_studio_saves_through_its_settings_call(studio):
    studio.answers.update(save=[_refused(404)], settings=[_status(last_good_at=200.0)])
    assert list(_check(studio)) == [False]
    assert studio.calls[-1] == ("settings", {"persist_mode": "essentials", "if_rev": 7})
    studio.answers["settings"] = [_status()]
    assert "the latest changes are not saved yet" in _refusal(studio), "no save ran since it was asked"
    studio.answers.update(status=[_status()], settings=[_status(state="behind", line="1 file(s) not copied")])
    assert "1 file(s) not copied. This older studio also counts" in _refusal(studio), "an agent may be why"
    job = {"op": "ktime", "name": "llama"}
    studio.answers.update(status=[_status([job])], settings=[_status(last_good_at=200.0)])
    assert "1 job still running (ktime llama)" in _refusal(studio)
    off = dict(_status(), settings={"persist_mode": "off"})
    studio.answers.update(status=[off], settings=[AssertionError("nothing is saved with saving off")])
    assert list(_check(studio)) == [False]
    studio.answers["status"] = [dict(_status(), volume={})]
    assert "too old to say whether its work is saved" in _refusal(studio)


def test_an_older_studio_is_switched_only_when_its_work_is_saved(studio):
    """It doesn't look by itself, and the other web function starts from the saved copy."""
    studio.args.set = ["nonpreemptible=true"]
    studio.answers.update(save=[_refused(404)], settings=[_status()])
    with pytest.raises(deploy.UnsavedWork, match="Nothing was switched"):
        deploy.cmd_settings(studio.args)
    assert not any("nonpreemptible" in (body or {}) for _name, body in studio.calls)
    studio.calls.clear()
    saved = _status(last_good_at=200.0)
    studio.answers.update(status=[_status(), _status(), dict(saved, settings_rev=8)], settings=[saved])
    deploy.cmd_settings(studio.args)
    assert studio.calls[-1] == ("settings", {"nonpreemptible": True, "if_rev": 8}), "the save made a revision"
    studio.args.discard_unsaved = True
    deploy.cmd_settings(studio.args)
    assert studio.calls[-1] == ("settings", {"nonpreemptible": True, "if_rev": 8}), "it refuses an unknown field"


def test_a_stop_of_an_older_studio_promises_no_second_look(studio, capsys):
    studio.answers.update(save=[_refused(404)], settings=[_status(last_good_at=200.0)], release=[{}])
    deploy.cmd_release(studio.args)
    said = capsys.readouterr().out
    assert studio.calls[-1] == ("release", {"what": "studio"}) and "stays up" not in said
    assert "an older studio, which doesn't look again before it stops" in said


@pytest.mark.parametrize("raises", [False, True])
def test_an_older_studio_whose_save_fails_is_not_stopped(studio, raises):
    """Its save fails inside the settings call, or in what that call answers."""
    line = "Saving is behind: the last good save was 9 h ago; 1 file(s) not copied: snapshot (disk full); retrying"
    behind = _status(state="behind", dirty_since=5.0, line=line)
    studio.answers.update(save=[_refused(404)], status=[_status(), behind],
                          settings=[_refused(500, "PermissionError") if raises else behind])
    assert line in _refusal(studio)


@pytest.mark.parametrize("exc", [urllib.error.URLError("timed out"), _refused(401, "the owner token is required"),
                                 ConnectionResetError("gone")])
def test_a_studio_that_does_not_answer_is_not_stopped(studio, exc):
    studio.answers["status"] = [exc]
    assert "it can't be known whether the studio's work is saved" in _refusal(studio)


def test_an_unread_container_count_or_a_missing_token_refuses_too(studio, monkeypatch):
    def gone(a):
        raise SystemExit("kg-s.json is missing")
    monkeypatch.setattr(deploy, "load_tokens", gone)
    assert "kg-s.json is missing" in _refusal(studio)

    def down(a):
        raise ConnectionError("Modal does not answer")
    monkeypatch.setattr(deploy, "running_web_functions", down)
    assert "Modal does not answer" in _refusal(studio) and studio.calls == []


def test_the_web_function_that_holds_no_work_is_passed_over(studio, monkeypatch):
    monkeypatch.setattr(deploy, "running_web_functions", lambda a: [False, True])
    studio.answers["status"] = [dict(_status(), passive=True), _status()]
    assert list(_check(studio)) == [True]
    assert [name for name, _ in studio.calls] == ["status", "status", "save"]
    studio.calls.clear()
    studio.answers["status"] = [dict(_status(), passive=True)]
    deploy.cmd_release(studio.args)
    assert [name for name, _ in studio.calls] == ["status", "status"], "a passive container alone is no running studio"


def test_a_studio_scaled_to_zero_is_counted_at_modal_and_never_asked(studio, monkeypatch):
    modal = pytest.importorskip("modal")
    counts = {"Web": 0}                              # an older app has no WebNP

    def from_name(app, fn, **kw):
        if fn not in counts:
            raise modal.exception.NotFoundError(fn)
        stats = SimpleNamespace(get_current_stats=lambda: SimpleNamespace(num_total_runners=counts[fn]))
        return lambda: SimpleNamespace(web=stats)
    monkeypatch.setattr(deploy, "running_web_functions", RUNNING_WEB_FUNCTIONS)
    monkeypatch.setattr(modal.Cls, "from_name", from_name)

    def never(*a, **k):
        raise AssertionError("a stopped studio was asked, which starts it")
    monkeypatch.setattr(deploy.urllib.request, "urlopen", never)
    monkeypatch.setattr(deploy, "load_tokens", never)
    assert _check(studio) == {}
    counts.update(Web=0, WebNP=1)
    assert deploy.running_web_functions(studio.args) == [True]


def test_a_release_of_the_studio_checks_before_it_posts(studio, monkeypatch, capsys):
    studio.answers["release"] = [{}]
    deploy.cmd_release(studio.args)
    assert [name for name, _ in studio.calls] == ["status", "save", "release"]
    assert studio.calls[-1][1] == {"what": "studio"} and "stays up if that fails" in capsys.readouterr().out
    studio.calls.clear()
    studio.answers["save"] = [_saved(state="unsaved", line="the latest changes are not saved: Volume busy")]
    with pytest.raises(deploy.UnsavedWork, match="Nothing was stopped"):
        deploy.cmd_release(studio.args)
    assert [name for name, _ in studio.calls] == ["status", "save"]
    studio.calls.clear()
    studio.args.discard_unsaved = True
    deploy.cmd_release(studio.args)
    assert studio.calls == [("release", {"what": "studio", "discard_unsaved": True})], "a status may hang there"
    studio.args.discard_unsaved = False
    studio.calls.clear()
    monkeypatch.setattr(deploy, "running_web_functions", lambda a: [])
    deploy.cmd_release(studio.args)
    assert studio.calls == [] and "is not running" in capsys.readouterr().out
