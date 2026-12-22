import json
import os
import time

from test_lease import FakeDict

import pytest

modal = pytest.importorskip("modal")

KEYS = {"at", "clean", "cause", "predecessor_heartbeat", "restored_save_at"}


class Vol:
    def commit(self):
        pass

    def reload(self):
        pass


@pytest.fixture()
def app_mod(tmp_path, monkeypatch):
    monkeypatch.setattr(modal, "is_local", lambda: False)   # no image build
    monkeypatch.setenv("KG_STUDIO_TOKENS_JSON", json.dumps({"owner": "o" * 32, "agents": {}}))
    import app
    monkeypatch.setattr(app, "STATE", str(tmp_path / "state"))
    monkeypatch.setattr(app, "VOL", str(tmp_path / "vol"))
    monkeypatch.setattr(app, "NOTES_FILE", str(tmp_path / "notes.json"))
    monkeypatch.setattr(app, "state", FakeDict())
    monkeypatch.setattr(app, "data_vol", Vol())
    monkeypatch.setattr(app, "apply_autoscaler", lambda s, idle_s=0.0, **k: {})
    monkeypatch.setattr(app, "apply_kbox_router", lambda s: {"managed": False, "why": "test"})
    monkeypatch.setattr(app, "restore_gpu_windows", lambda: [])
    from lineinfo_split import items
    items.prepare(f"{app.STATE}/data")
    items.ensure_work_layout(f"{app.STATE}/work")
    (tmp_path / "state" / "data" / "k1.json").write_text("{}")
    app.state.put("settings:1", dict(app.DEFAULTS))
    app.state.put("settings_n", 1)
    return app


def start(app, monkeypatch, seen):
    import frontdoor
    d = app.Deployment("Web", False)
    monkeypatch.setattr(frontdoor, "make_server", lambda *a, **k: object())
    monkeypatch.setattr(frontdoor, "serve_in_thread", lambda srv: None)
    for name in ("watch_kbox_url_if_pending", "_ensure_viewer", "heartbeat", "seed_examples",
                 "loop", "offer_tutorials", "after_door"):
        monkeypatch.setattr(d, name, lambda *a, **k: None)
    path = os.path.join(app.STATE, "kg_restart.json")

    def serves():
        with open(path) as f:
            seen.append(json.load(f))
    monkeypatch.setattr(d, "start_serves", serves)
    d.actor_key = b"k" * 32
    d.start()
    return d


def a_save(app, d):
    d.holds_lease = lambda: True
    assert d.sync()["changed"] is not None
    d.lease.extra = {"saved_at": d._last_good_at}
    assert d.lease.beat()


def test_a_killed_predecessor_is_named_in_status_and_in_the_file(app_mod, monkeypatch):
    app = app_mod
    seen = []
    first = start(app, monkeypatch, seen)
    assert seen and set(seen[0]) == KEYS and seen[0]["clean"] is True     # the first start ever
    a_save(app, first)
    saved_at, beat_at = first._last_good_at, first.lease.last_beat
    rec = app.state.get(f"lease:{first.lease.n}")
    app.state.put(f"lease:{first.lease.n}", dict(rec, ts=time.time() - 3 * app.LEASE_S))
    beat_at = time.time() - 3 * app.LEASE_S
    seen.clear()
    d = start(app, monkeypatch, seen)
    got = seen[0]
    assert set(got) == KEYS, "exactly the contract's keys"
    assert got["clean"] is False and got["at"] == d.boot["t0"]
    assert got["predecessor_heartbeat"] == pytest.approx(beat_at)
    assert got["restored_save_at"] == pytest.approx(saved_at)
    assert "without its final save" in got["cause"] and "never released" in got["cause"]
    assert f"lease:{first.lease.n}" in got["cause"]
    st = d.status()["restart"]
    assert {k: st[k] for k in KEYS} == got
    assert st["predecessor"]["released"] is False and st["restored_age_s"] >= 0
    assert not os.path.exists(os.path.join(app.STATE, "kg_restart.json.tmp")), "written atomically"
    with open(app.NOTES_FILE) as f:                    # and in the notes, from which the page tells the person
        told = json.load(f)["restart"]
    assert told["clean"] is False and told["restored_save_at"] == got["restored_save_at"]
    # nobody looked before that container stopped cleanly, so the next one still tells of it
    a_save(app, d)
    d.shutdown()
    start(app, monkeypatch, seen)
    with open(app.NOTES_FILE) as f:
        after = json.load(f)["restart"]
    assert after["clean"] is True and after["last_unclean"] == {"at": told["at"], "restored_save_at": told["restored_save_at"]}


def killed(app, d, unclean_restarts=None):
    """``d`` saves and is killed. ``unclean_restarts`` stands for what it passes on, if not its own."""
    a_save(app, d)
    rec = app.state.get(f"lease:{d.lease.n}")
    app.state.put(f"lease:{d.lease.n}", dict(rec, ts=time.time() - 3 * app.LEASE_S,
                                             unclean_restarts=unclean_restarts or d._unclean_restarts))


def test_two_killed_containers_in_a_row_tell_of_the_work_that_the_first_one_lost(app_mod, monkeypatch):
    from lineinfo_split.serve import deployment_notes
    app, seen = app_mod, []
    first = start(app, monkeypatch, seen)
    killed(app, first)
    second = start(app, monkeypatch, seen)
    time.sleep(0.01)
    killed(app, second)
    third = start(app, monkeypatch, seen)
    with open(app.NOTES_FILE) as f:
        notes = json.load(f)
    assert first._last_good_at < second._last_good_at
    assert deployment_notes.unsaved_restart(notes) == {"at": third.boot["t0"],
                                                       "saved_at": first._last_good_at}


def test_containers_killed_every_two_days_name_no_save_from_before_the_last_three_days(app_mod, monkeypatch):
    from lineinfo_split.serve import deployment_notes
    app, seen, day = app_mod, [], 86400
    first = start(app, monkeypatch, seen)
    killed(app, first)
    second = start(app, monkeypatch, seen)
    # as if there had been restarts four and two days ago
    now = second.boot["t0"]
    older, recent = ({"at": now - days * day, "restored_save_at": now - days * day - 60} for days in (4, 2))
    killed(app, second, [older, recent])
    third = start(app, monkeypatch, seen)
    with open(app.NOTES_FILE) as f:
        notes = json.load(f)
    # the loss of two days ago is still news, and that of four days ago no longer is
    assert deployment_notes.unsaved_restart(notes) == {"at": third.boot["t0"], "saved_at": recent["restored_save_at"]}
    assert third._unclean_restarts == [recent, {"at": third.boot["t0"], "restored_save_at": second._last_good_at}]


@pytest.mark.parametrize("apart_s", [60, 3600, 3 * 3600])
def test_a_studio_that_keeps_crashing_passes_on_a_short_list_with_every_loss(app_mod, monkeypatch, apart_s):
    """It names every loss of the last three days, and none from long before them."""
    app = app_mod
    d = start(app, monkeypatch, [])
    at, crashes = d.boot["t0"], []
    for n in range(100):
        at += apart_s
        crashes.append({"at": at, "restored_save_at": at - 30})
        d.lease.predecessor = n + 1, {"holder": "killed", "ts": at - 20, "saved_at": at - 30}
        d.boot["t0"] = at
        d.note_restart()
        news = [c for c in crashes if at - c["at"] < d.UNSEEN_S]
        told = d._last_unclean()
        assert len(d._unclean_restarts) <= 41 and told["at"] == at
        assert at - 1.1 * d.UNSEEN_S < told["restored_save_at"] <= news[0]["restored_save_at"]


def test_a_start_that_fails_still_passes_the_losses_on(app_mod, monkeypatch):
    app, seen = app_mod, []
    first = start(app, monkeypatch, seen)
    killed(app, first)
    second = start(app, monkeypatch, seen)
    lost_since = second._last_unclean()
    a_save(app, second)
    second.shutdown()

    def unreadable(self):
        raise OSError(5, "Input/output error")
    with monkeypatch.context() as patch:
        patch.setattr(app.Deployment, "restore", unreadable)
        with pytest.raises(OSError):
            start(app, monkeypatch, seen)
    newest = app.state.get(f"lease:{second.lease.n + 1}")
    assert newest["unclean_restarts"] == [lost_since], "written before the restore, so also when it is killed there"
    app.state.put(f"lease:{second.lease.n + 1}", dict(newest, ts=time.time() - 3 * app.LEASE_S))
    assert start(app, monkeypatch, seen)._last_unclean()["restored_save_at"] == lost_since["restored_save_at"]


def test_a_clean_stop_and_a_failed_final_save_read_differently(app_mod, monkeypatch):
    app = app_mod
    seen = []
    first = start(app, monkeypatch, seen)
    a_save(app, first)
    first.shutdown()                                   # the exit handler: final save, release
    rec = app.state.get(f"lease:{first.lease.n}")
    assert rec["released"] and rec["final_save"] == "ok" and rec["saved_at"] >= first.boot["t0"]
    seen.clear()
    second = start(app, monkeypatch, seen)
    assert seen[0]["clean"] is True and "stopped cleanly" in seen[0]["cause"]
    second.holds_lease = lambda: True

    def boom(final=False):
        raise OSError(28, "No space left on device")
    monkeypatch.setattr(second, "sync", boom)
    monkeypatch.setattr(app.Deployment, "FINAL_BUDGET_S", 1)
    second.shutdown()
    rec = app.state.get(f"lease:{second.lease.n}")
    assert rec["released"] and "No space left" in rec["final_save"]
    seen.clear()
    start(app, monkeypatch, seen)
    assert seen[0]["clean"] is False and "final save did not complete" in seen[0]["cause"]
    assert "No space left" in seen[0]["cause"]


def test_the_notice_is_never_saved_or_restored(app_mod, monkeypatch):
    app = app_mod
    import persist
    assert persist.classify("kg_restart.json") == "skip"
    seen = []
    d = start(app, monkeypatch, seen)
    d.holds_lease = lambda: True
    d.sync()
    names = [f for _, _, fs in os.walk(app.VOL) for f in fs]
    assert names and "kg_restart.json" not in names
    assert not any(p.endswith("kg_restart.json") for _, p in persist._walk(app.STATE))
