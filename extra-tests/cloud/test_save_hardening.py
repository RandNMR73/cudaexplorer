import contextlib
import functools
import json
import os
import subprocess
import threading
import time
from pathlib import Path

from test_lease import FakeDict
from wait import wait_until

import pytest

modal = pytest.importorskip("modal")


SAVED = "kscope-items-v2"          # the saved snapshot's folder on the Volume (app.py)
# A save commits its new snapshot, then the retirement of the one it replaced (persist.finish_save);
# the fixture's first save has none to retire, so it commits once.
SAVE_COMMITS = 2


class FlakyVol:

    def __init__(self, fails=0):
        self.fails, self.commits, self.tries = fails, 0, 0
        self.root, self.committed = None, {}

    def commit(self):
        self.tries += 1
        if self.fails:
            self.fails -= 1
            raise RuntimeError("commit failed: Volume busy")
        self.commits += 1
        if self.root:
            base = os.path.join(self.root, SAVED)
            self.committed = {os.path.relpath(os.path.join(d, f), base): open(os.path.join(d, f), "rb").read()
                              for d, _, fs in os.walk(base) for f in fs}

    def reload(self):
        pass


@pytest.fixture()
def dep(tmp_path, monkeypatch):
    monkeypatch.setattr(modal, "is_local", lambda: False)   # no image build
    monkeypatch.setenv("KG_STUDIO_TOKENS_JSON", json.dumps({"owner": "o" * 32, "agents": {}}))
    import app
    monkeypatch.setattr(app, "STATE", str(tmp_path / "state"))
    monkeypatch.setattr(app, "VOL", str(tmp_path / "vol"))
    monkeypatch.setattr(app, "NOTES_FILE", str(tmp_path / "notes.json"))
    monkeypatch.setattr(app, "state", FakeDict())
    vol = FlakyVol()
    vol.root = str(tmp_path / "vol")
    monkeypatch.setattr(app, "data_vol", vol)
    monkeypatch.setattr(app, "apply_autoscaler", lambda s, idle_s=0.0, **k: {})
    monkeypatch.setattr(app, "apply_kbox_router", lambda s: {"managed": False, "why": "test"})
    monkeypatch.setattr(app, "restore_gpu_windows", lambda: [])
    from lineinfo_split import items
    items.prepare(f"{app.STATE}/data")
    items.ensure_work_layout(f"{app.STATE}/work")
    (tmp_path / "state" / "data" / "k1.json").write_text("{}")
    app.state.put("settings:1", dict(app.DEFAULTS))
    app.state.put("settings_n", 1)
    d = app.Deployment("Web", False)
    monkeypatch.setattr(d, "LOOP_POLL_S", 0.02)
    d.holds_lease = lambda: True
    d.refresh_settings()
    assert d.sync()["changed"]
    return app, d


def notes(app):
    return json.loads(open(app.NOTES_FILE).read())


def write(app, rel, data=b"{}"):
    p = os.path.join(app.STATE, rel)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "wb") as f:
        f.write(data)
    return p


def on_volume(app, rel):
    return os.path.exists(os.path.join(app.VOL, SAVED, rel))


def run_loop(d, seconds, until=None):
    t = threading.Thread(target=d.loop, daemon=True)
    t.start()
    try:
        if until is not None:
            wait_until(until, timeout_s=max(seconds, 5.0))
        else:
            time.sleep(seconds)
    finally:
        d.stop.set()
        t.join(5)


@pytest.mark.parametrize("during", ["second_edit", "again", "shutdown", "lease", "final", "io_error"])
def test_a_newer_edit_can_restart_one_background_save(dep, monkeypatch, during):
    app, d = dep
    name = "data/in_progress.json"
    path = Path(write(app, name, b"first edit"))
    saved = Path(app.VOL, SAVED, name)
    original = d.persist._copy
    copies = []

    def editing(src, dst, mtime):
        original(src, dst, mtime)
        if src != str(path):
            return
        copies.append(path.read_bytes())
        if during == "io_error":
            raise OSError("a source file changed during the save")
        if len(copies) == 1 or during == "again":
            path.write_bytes(b"second edit" if len(copies) == 1 else b"third")
            if during == "shutdown":
                d._closing = time.time()
            if during == "lease":
                d.holds_lease = lambda: False
            d.mark_dirty()

    monkeypatch.setattr(d.persist, "_copy", editing)
    d.mark_dirty()
    report = d.sync(final=during == "final")
    if during in ("second_edit", "final"):
        assert copies == [b"first edit", b"second edit"]
        assert report["changed"] and report["source_retries"] == 1 and not report["failed"]
        assert saved.read_bytes() == app.data_vol.committed[name] == b"second edit"
        assert d.save_status()["counts"]["copy_failures"] == 0
        assert d.save_status()["state"] == "saving"
        assert d.dirty.is_set()  # Never clear an in-flight change on its author's behalf.
    else:
        assert len(copies) == (d.persist.ROUNDS if during == "again" else 1)
        assert not saved.exists() and name not in app.data_vol.committed
        assert report.get("failed") or report.get("refused") or during == "shutdown" and d.dirty.is_set()
        if during in ("io_error", "again"):
            assert d.save_status()["counts"]["copy_failures"] == 1
            assert d.save_status()["state"] == "behind"


def test_a_deleted_kernel_goes_though_a_newer_edit_overtook_its_save(dep, monkeypatch):
    """A deleted file only goes with a save that works, because it may have another name now."""
    from lineinfo_split import items
    app, d = dep
    items.heads.claim(f"{app.STATE}/data", "gone")
    write(app, "work/gone/gone.cu", b"private")
    edited = write(app, "data/edited.json", b"saved before")
    d.sync()
    assert app.data_vol.committed["work/gone/gone.cu"] == b"private"
    Path(edited).write_bytes(b"0")
    os.unlink(os.path.join(app.STATE, "data/k1.json"))
    items.retire_kernels(f"{app.STATE}/data", ["gone"], paths=[f"{app.STATE}/work/gone"])
    real = d.persist._copy

    def copy(src, target, mtime=None):
        real(src, target, mtime)
        if src == edited:
            Path(edited).write_bytes(os.urandom(8))
    monkeypatch.setattr(d.persist, "_copy", copy)
    assert d.sync()["failed"]
    assert "work/gone/gone.cu" not in app.data_vol.committed and "data/k1.json" in app.data_vol.committed
    assert app.data_vol.committed["data/edited.json"] == b"saved before"
    monkeypatch.setattr(d.persist, "_copy", real)
    d.sync()
    assert "data/k1.json" not in app.data_vol.committed


@pytest.mark.parametrize("stop_begins", ["during the copy", "during the deletions"])
def test_a_stop_during_an_overtaken_save_keeps_its_time_for_the_edits(dep, monkeypatch, stop_begins):
    """The deletions alone rebuild the whole older copy, and the last look at the exit takes them."""
    from lineinfo_split import items
    app, d = dep
    items.heads.claim(f"{app.STATE}/data", "gone")
    write(app, "work/gone/gone.cu", b"private")
    edited = write(app, "data/edited.json", b"saved before")
    d.sync()
    items.retire_kernels(f"{app.STATE}/data", ["gone"], paths=[f"{app.STATE}/work/gone"])
    Path(edited).write_bytes(b"0")
    copy, deleted, tries = d.persist._copy, d.persist._deleted_items, app.data_vol.tries

    def stops():
        d._closing = time.time()

    def overtaken(src, target, mtime=None):
        copy(src, target, mtime)
        if src == edited:
            Path(edited).write_bytes(os.urandom(8))
            if stop_begins == "during the copy":
                stops()
    with monkeypatch.context() as patch:
        patch.setattr(d.persist, "_copy", overtaken)
        patch.setattr(d.persist, "_deleted_items", lambda *a: (stops(), deleted(*a))[1])
        report = d.sync()
    assert report["failed"] and not report["changed"] and app.data_vol.tries == tries
    d._serves_gone = True
    d.sync(final=True)
    assert app.data_vol.committed["data/edited.json"] == Path(edited).read_bytes()
    assert "work/gone/gone.cu" not in app.data_vol.committed


def test_an_active_volume_commit_is_not_a_waiting_retry(dep, monkeypatch):
    app, d = dep
    write(app, "data/ordinary.json")
    d.mark_dirty()
    observed = []
    commit = app.data_vol.commit

    def during_commit():
        # An edit can publish the studio notes before the Volume replies.
        d.mark_dirty()
        facts = d.save_status()
        notes = json.loads(Path(app.NOTES_FILE).read_text())["save"]
        observed.append((facts["state"], facts["commit_pending"], facts["reason"],
                         facts["next_retry_s"], notes["state"]))
        commit()

    monkeypatch.setattr(app.data_vol, "commit", during_commit)
    assert d.sync()["changed"]
    # the edit's commit, then the one that removes the older copy, when the edit is safe already
    assert observed == [("saving", pending, None, None, "saving") for pending in (True, False)]
    assert d.dirty.is_set() and not d.save_status()["commit_pending"]


def test_a_failed_commit_is_retried_though_the_files_already_match(dep):
    app, d = dep
    app.data_vol.fails = 1
    write(app, "data/k2.json")
    rep = d.sync()
    assert "Volume busy" in rep["commit_error"]
    sv = d.save_status()
    assert sv["state"] == "behind" and sv["commit_pending"] and sv["counts"]["commit_failures"] == 1
    assert sv["unsaved_files"] == 1 and sv["unsaved_bytes"] == 2
    rep = d.sync()                                   # the mirror changes nothing now
    assert not rep.get("commit_error") and app.data_vol.commits == 1 + SAVE_COMMITS
    sv = d.save_status()
    assert sv["state"] == "saving" and not sv["commit_pending"] and sv["unsaved_files"] == 0
    assert sv["counts"]["commit_failures"] == 1      # a running count, not reset by success


def test_a_newer_edit_reaches_the_mount_though_the_last_commit_failed(dep):
    """Modal publishes the mount by itself, so the newest edit belongs there, also while commits fail."""
    app, d = dep
    app.data_vol.fails = 2
    write(app, "data/k2.json", b"first")
    assert "Volume busy" in d.sync()["commit_error"]
    write(app, "data/k2.json", b"second")
    assert "Volume busy" in d.sync()["commit_error"]
    assert Path(app.VOL, SAVED, "data/k2.json").read_bytes() == b"second"
    assert not Path(app.VOL, SAVED + ".previous", "data/k2.json").exists(), "the last confirmed copy is kept"
    assert not list(Path(app.VOL).glob(SAVED + ".candidate-*")), "the replaced copy fills the Volume"
    assert not d.sync().get("commit_error")
    assert app.data_vol.committed["data/k2.json"] == b"second"
    assert [name for name in os.listdir(app.VOL) if name.startswith(SAVED)] == [SAVED], "the older copies are gone"


def test_recovering_a_pending_snapshot_checks_the_lease_before_its_commit(dep, monkeypatch):
    app, d = dep
    app.data_vol.fails = 1
    write(app, "data/k2.json")
    d.sync()
    previous = Path(app.VOL, "kscope-items-v2.previous")
    assert previous.is_dir()
    real = d.persist.mirror
    def late(*args, **kwargs):
        report = real(*args, **kwargs)
        assert not report["changed"]
        d.holds_lease = lambda: False
        return report
    monkeypatch.setattr(d.persist, "mirror", late)
    tries = app.data_vol.tries
    assert "late" in d.sync()["refused"]
    assert app.data_vol.tries == tries and previous.is_dir()


def test_the_loop_retries_a_failed_commit_with_backoff(dep, monkeypatch):
    app, d = dep
    # the second backoff is long enough that a loaded box cannot blur the first retry into it
    monkeypatch.setattr(app.Deployment, "RETRY_BACKOFF_S", (0.05, 2.0))
    app.data_vol.fails = 2
    stamps = []
    real = app.data_vol.commit
    app.data_vol.commit = lambda: (stamps.append(time.time()), real())[1]
    write(app, "data/k2.json")
    d.mark_dirty()
    run_loop(d, 20, until=lambda: app.data_vol.commits == 1 + SAVE_COMMITS and d.save_status()["state"] == "saving")
    assert app.data_vol.commits == 1 + SAVE_COMMITS and len(stamps) == 2 + SAVE_COMMITS
    assert stamps[1] - stamps[0] < 1.0 and stamps[2] - stamps[1] >= 1.9
    assert d.save_status()["state"] == "saving"


def test_a_failed_copy_keeps_saving_behind_and_is_named(dep, monkeypatch):
    app, d = dep
    real = d.persist._copy

    def copy(src, dst, mtime):
        if src.endswith("big.json"):
            raise OSError(28, "No space left on device")
        real(src, dst, mtime)
    monkeypatch.setattr(d.persist, "_copy", copy)
    write(app, "data/big.json", b"x" * 1000)
    os.unlink(os.path.join(app.STATE, "data/k1.json"))
    d.sync()
    assert on_volume(app, "data/k1.json")      # big.json may be this file under a new name, and it isn't saved yet
    sv = d.save_status()
    assert sv["state"] == "behind" and sv["counts"]["copy_failures"] == 1
    assert sv["unsaved_files"] == 2 and sv["unsaved_bytes"] == 1000     # the deletion waits too
    assert "data/big.json" in sv["reason"] and "No space left" in sv["reason"]
    assert d.dirty.is_set() or d._retry_at                # it will be tried again
    monkeypatch.setattr(d.persist, "_copy", real)
    d.sync()
    assert on_volume(app, "data/big.json") and d.save_status()["state"] == "saving"
    assert not on_volume(app, "data/k1.json")


def test_status_says_the_age_of_the_last_good_save_and_what_is_unsaved(dep):
    app, d = dep
    st = d.status()["volume"]["save"]
    assert st["state"] == "saving" and 0 <= st["last_good_age_s"] < 5
    assert st["unsaved_files"] == 0 and st["line"] is None
    app.data_vol.fails = 99
    write(app, "data/k2.json", b"x" * 2048)
    d.sync()
    d._last_good_at -= 300                              # as if five minutes went by
    st = d.status()["volume"]["save"]
    assert st["state"] == "behind" and st["last_good_age_s"] >= 300
    assert st["unsaved_files"] == 1 and st["unsaved_bytes"] == 2048
    assert "5 min" in st["line"] and "1 file" in st["line"] and "retry" in st["line"]


def test_the_notes_for_mcp_carry_the_save_facts(dep):
    app, d = dep
    app.data_vol.fails = 99
    write(app, "data/k2.json", b"x" * 10)
    d.sync()
    got = notes(app)["save"]
    assert got["state"] == "behind" and got["last_good_at"] == d._last_good_at
    assert got["unsaved_files"] == 1 and got["overdue_after_s"] > 0
    assert "Volume busy" in got["reason"]


@pytest.mark.parametrize("why", ["a newer edit", "a newer edit and a refused settings copy", "a full disk"])
def test_only_a_save_that_a_newer_edit_overtook_says_so(dep, monkeypatch, why):
    """The page waits a minute before it warns of an overtaken save, and warns of every other failure at once."""
    app, d = dep
    edited = write(app, "data/k2.json", b"0")
    real = d.persist._copy

    def copy(src, target, mtime=None):
        if src == edited and why == "a full disk":
            raise OSError(28, "No space left on device")
        real(src, target, mtime)
        if src == edited:
            write(app, "data/k2.json", os.urandom(8))
    monkeypatch.setattr(d.persist, "_copy", copy)
    if "settings" in why:
        monkeypatch.setattr(d, "write_settings_copy", lambda: (_ for _ in ()).throw(OSError(28, "full")))
    d.sync()
    got = notes(app)["save"]
    assert got["state"] == "behind" and got["overtaken"] is (why == "a newer edit"), got
    monkeypatch.setattr(d.persist, "_copy", real)
    monkeypatch.setattr(d, "write_settings_copy", lambda: False)
    d.sync()
    assert notes(app)["save"]["overtaken"] is False


def test_unsaved_changes_past_the_overdue_time_are_behind(dep):
    app, d = dep
    d.mark_dirty()
    assert d.save_status()["state"] == "saving"
    d._dirty_since -= d.OVERDUE_S + 1
    sv = d.save_status()
    assert sv["state"] == "behind" and "overdue" in sv["line"]


def test_a_refused_save_is_frozen(dep, monkeypatch):
    app, d = dep
    monkeypatch.setattr(d.persist, "MAX_CAP_MB", 0)
    write(app, "data/k2.json", b"x" * 100)
    d.sync()
    sv = d.save_status()
    assert sv["state"] == "frozen" and "hard maximum" in sv["reason"]
    assert sv["unsaved_files"] == 1


def test_a_fenced_container_reads_frozen_before_its_next_sync(dep):
    app, d = dep
    d.fenced = "another container holds the data lease"
    sv = d.save_status()
    assert sv["state"] == "frozen" and "another container" in sv["reason"]


def test_saving_off_is_its_own_state(dep):
    app, d = dep
    d.settings = dict(d.settings, persist_mode="off")
    d.sync()
    assert d.save_status()["state"] == "off"


def test_a_long_operation_is_saved_while_it_runs(dep, monkeypatch):
    app, d = dep
    monkeypatch.setattr(d.persist, "MAX_INTERVAL_S", 0.05)
    d.last_activity = time.time()
    t = threading.Thread(target=d.loop, daemon=True)
    t.start()
    try:
        write(app, "work/k/k.cu", b"__global__ void k(){}")   # no request completes
        wait_until(lambda: "work/k/k.cu" in app.data_vol.committed, timeout_s=10)
    finally:
        d.stop.set()
        t.join(5)
    assert app.data_vol.committed.get("work/k/k.cu") == b"__global__ void k(){}"   # durable, not just copied


def test_a_late_beat_keeps_the_previous_snapshot_and_is_not_a_fence(dep, monkeypatch):
    app, d = dep
    for i in range(3):
        write(app, f"data/n{i}.json")
    asks = []
    d.holds_lease = lambda: (asks.append(1), len(asks) < 3)[1]
    monkeypatch.setattr(d.persist, "BATCH", 1)
    rep = d.sync()
    assert rep["refused"] and app.data_vol.commits == 1          # only the fixture's
    sv = d.save_status()
    assert not sv["commit_pending"] and d.dirty.is_set()  # the previous snapshot stays authoritative
    assert not any(on_volume(app, f"data/n{i}.json") for i in range(3))
    assert "late" in rep["refused"] and d.fenced is None
    assert d.dirty.is_set()                                      # tried again at the next beat
    d.holds_lease = lambda: True
    d.sync()
    assert app.data_vol.commits == 1 + SAVE_COMMITS and d.save_status()["state"] == "saving"
    assert all(on_volume(app, f"data/n{i}.json") for i in range(3))


def test_the_final_sync_retries_its_commit(dep, monkeypatch):
    app, d = dep
    monkeypatch.setattr(app.Deployment, "FINAL_RETRY_S", (0.01, 0.01))
    app.data_vol.fails = 2
    write(app, "data/k2.json")
    d.sync(final=True)
    assert app.data_vol.commits == 1 + SAVE_COMMITS and d.save_status()["state"] == "saving"


def test_the_defaults_of_the_note(dep):
    app, _ = dep
    assert app.DEFAULTS["warm_minutes"] == 3
    assert app._COMMON["scaledown_window"] == 3 * 60


def test_a_fence_mid_mirror_is_frozen(dep, monkeypatch):
    app, d = dep
    for i in range(3):
        write(app, f"data/n{i}.json")
    asks = []

    def holds():
        asks.append(1)
        if len(asks) >= 3:
            d.fenced = "another container holds the data lease"
            return False
        return True
    d.holds_lease = holds
    monkeypatch.setattr(d.persist, "BATCH", 1)
    d.sync()
    assert d.save_status()["state"] == "frozen" and app.data_vol.commits == 1
    d.holds_lease = lambda: True
    d.sync()                                       # a fenced container never commits again
    assert app.data_vol.commits == 1


def test_a_settings_copy_the_mount_refuses_is_said_and_the_rest_committed(dep, monkeypatch):
    app, d = dep

    def refuse():
        raise OSError(28, "No space left on device")
    monkeypatch.setattr(d, "write_settings_copy", refuse)
    write(app, "data/k2.json")
    rep = d.sync()
    assert app.data_vol.commits == 1 + SAVE_COMMITS and on_volume(app, "data/k2.json")
    sv = d.save_status()
    assert sv["state"] == "behind" and "settings.json" in sv["reason"] and d._retry_at
    monkeypatch.undo()


def test_the_notes_hold_the_age_of_a_change_before_any_sync_runs(dep):
    app, d = dep
    assert notes(app)["save"]["dirty_since"] is None
    d.mark_dirty()
    assert notes(app)["save"]["dirty_since"] == d._dirty_since


def test_snapshot_publication_checks_the_lease(tmp_path):
    import persist
    from lineinfo_split import items
    local, vol = tmp_path / "l", tmp_path / "v"
    items.prepare(str(local / "data"))
    for i in range(5):
        p = local / "data" / f"old{i}.json"
        p.write_text("{}")
    assert persist.mirror(str(local), str(vol), "essentials", 1 << 20)["changed"]
    before = {p.relative_to(vol): p.read_bytes() for p in vol.rglob("*") if p.is_file()}
    for i in range(5):
        (local / "data" / f"old{i}.json").unlink()
    (local / "data" / "keep.json").write_text("{}")
    asks = []
    r = persist.mirror(str(local), str(vol), "essentials", 1 << 20,
                       still_mine=lambda: (asks.append(1), len(asks) < 2)[1])
    assert r["lease_stop"] and not r["changed"]
    assert {p.relative_to(vol): p.read_bytes() for p in vol.rglob("*") if p.is_file()} == before
    assert not list(vol.parent.glob(vol.name + ".candidate-*"))


def test_a_file_deleted_mid_walk_does_not_stop_a_save(tmp_path, monkeypatch):
    import persist
    local = tmp_path / "l"
    from lineinfo_split import items
    items.prepare(str(local / "data"))
    (local / "data" / "a.json").write_text("{}")
    real = persist._walk
    monkeypatch.setattr(persist, "_walk", lambda root: [*real(root), ("data/gone.json", str(local / "data/gone.json"))])
    assert persist.signature(str(local), "essentials", 1 << 20)


def test_a_save_that_raises_is_behind_and_retried(dep, monkeypatch):
    app, d = dep
    calls = []
    real = d.persist.mirror

    def boom(*a, **k):
        calls.append(1)
        if len(calls) == 1:
            raise ValueError("unexpected")
        return real(*a, **k)
    monkeypatch.setattr(d.persist, "mirror", boom)
    monkeypatch.setattr(app.Deployment, "RETRY_BACKOFF_S", (0.1,))
    write(app, "data/k2.json")
    d.mark_dirty()
    seen = []
    run_loop(d, 15, until=lambda: (seen.append(d.save_status()["state"]), on_volume(app, "data/k2.json"))[1])
    assert "behind" in seen and on_volume(app, "data/k2.json") and len(calls) >= 2


def test_a_lease_check_that_raises_keeps_the_previous_snapshot_and_retries(dep, monkeypatch):
    app, d = dep
    for i in range(3):
        write(app, f"data/n{i}.json")
    asks = []

    def holds():
        asks.append(1)
        if len(asks) == 3:
            raise RuntimeError("Dict unavailable")
        return True
    d.holds_lease = holds
    monkeypatch.setattr(d.persist, "BATCH", 1)
    rep = d.sync()
    # a check that raises reads as a late beat: the save stops before its snapshot reaches the mount
    assert rep["refused"] and not d.save_status()["commit_pending"] and d.dirty.is_set()
    d.holds_lease = lambda: True
    d.sync()
    assert all(on_volume(app, f"data/n{i}.json") for i in range(3))


def test_the_final_retry_stops_when_the_lease_is_gone(dep, monkeypatch):
    app, d = dep
    monkeypatch.setattr(app.Deployment, "FINAL_RETRY_S", (0.01, 0.01))
    app.data_vol.fails = 5
    write(app, "data/k2.json")
    tries = app.data_vol.tries
    d.holds_lease = lambda: app.data_vol.tries == tries     # gone once the first commit was tried
    d.sync(final=True)
    assert app.data_vol.tries == tries + 1


def test_the_final_retry_keeps_to_the_exit_handlers_time(dep, monkeypatch):
    app, d = dep
    monkeypatch.setattr(app.Deployment, "FINAL_RETRY_S", (1,))
    app.data_vol.fails = 5
    write(app, "data/k2.json")
    d._closing = time.time() - 19.5
    tries = app.data_vol.tries
    d.sync(final=True)
    assert app.data_vol.tries == tries + 1


def test_after_shutdown_began_only_the_final_sync_runs(dep):
    app, d = dep
    d._closing = time.time()
    write(app, "data/k2.json")
    assert "does not write" in d.sync()["refused"] and not on_volume(app, "data/k2.json")
    d.sync(final=True)
    assert on_volume(app, "data/k2.json")


def test_a_failing_save_is_paced_by_its_backoff_not_by_new_changes(dep, monkeypatch):
    app, d = dep
    app.data_vol.fails = 99
    write(app, "data/k2.json")
    d.sync()
    d._retry_at = time.time() + 60
    tries = app.data_vol.tries
    d.mark_dirty()
    run_loop(d, 3.5)
    assert app.data_vol.tries == tries


def test_notes_that_failed_to_publish_are_tried_again(dep, monkeypatch):
    app, d = dep
    monkeypatch.setattr(app, "NOTES_FILE", "/proc/nope/notes.json")
    d._notes_facts = None
    d.write_notes()
    assert d._notes_facts is None


def test_one_file_failing_twice_is_one_unsaved_file(dep, monkeypatch):
    app, d = dep
    app.data_vol.fails = 99
    write(app, "data/k2.json", b"x" * 10)
    d.sync()                                        # copied, but its commit fails
    real = d.persist._copy
    monkeypatch.setattr(d.persist, "_copy", lambda *a: (_ for _ in ()).throw(OSError(28, "full")))
    write(app, "data/k2.json", b"x" * 20)
    app.data_vol.fails = 0
    d.sync()                                        # the pending commit goes through
    d.sync()                                        # the new copy of the same file fails
    sv = d.save_status()
    assert sv["unsaved_files"] == 1 and sv["unsaved_bytes"] == 20
    app.data_vol.fails = 0
    monkeypatch.setattr(d.persist, "_copy", real)
    d.sync()
    assert app.data_vol.committed["data/k2.json"] == b"x" * 20
    assert d.save_status()["state"] == "saving"


def test_a_failing_dict_flush_does_not_stop_saving(dep, monkeypatch):
    app, d = dep
    monkeypatch.setattr(d.persist, "MAX_INTERVAL_S", 1)
    monkeypatch.setattr(app.state, "put", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("Dict down")))
    d.last_activity = time.time() + 1               # a flush is due every tick
    d._flushed_activity = 0
    write(app, "work/k/k.cu", b"k")
    run_loop(d, 10, until=lambda: "work/k/k.cu" in app.data_vol.committed)
    assert app.data_vol.committed.get("work/k/k.cu") == b"k"


def test_turning_saving_on_publishes_the_new_mode_with_its_change(dep):
    app, d = dep
    d.update_settings({"persist_mode": "off", "if_rev": d.settings_rev})
    d.sync = lambda final=False: {}                 # the save after the change hangs, as it were
    d.update_settings({"persist_mode": "essentials", "if_rev": d.settings_rev})
    got = notes(app)["save"]
    assert got["state"] != "off" and got["dirty_since"] is not None


def test_a_save_that_raises_outside_the_loop_is_retried(dep, monkeypatch):
    app, d = dep
    monkeypatch.setattr(d.persist, "mirror", lambda *a, **k: (_ for _ in ()).throw(ValueError("x")))
    with pytest.raises(ValueError):
        d.sync()
    assert d._retry_at and d.save_status()["state"] == "behind"
    assert notes(app)["save"]["state"] == "behind"


def test_a_settings_copy_that_failed_counts_as_unsaved(dep, monkeypatch):
    app, d = dep
    monkeypatch.setattr(d, "write_settings_copy",
                        lambda: (_ for _ in ()).throw(OSError(28, "No space left on device")))
    d.sync()
    assert d.save_status()["unsaved_files"] == 1


def test_a_stalled_dict_flush_does_not_stop_saving(dep, monkeypatch):
    app, d = dep
    monkeypatch.setattr(d.persist, "MAX_INTERVAL_S", 1)
    hang = threading.Event()
    monkeypatch.setattr(app.state, "put", lambda *a, **k: hang.wait(30))
    d.last_activity = time.time() + 1
    d._flushed_activity = 0
    write(app, "work/k/k.cu", b"k")
    try:
        run_loop(d, 10, until=lambda: "work/k/k.cu" in app.data_vol.committed)
    finally:
        hang.set()
    assert app.data_vol.committed.get("work/k/k.cu") == b"k"


def test_the_cap_default_is_4096_and_a_stored_cap_is_kept(dep):
    app, d = dep
    assert app.DEFAULTS["persist_cap_mb"] == d.persist.DEFAULT_CAP_MB == 4096
    assert app._merged({})["persist_cap_mb"] == 4096
    assert app._merged({"persist_cap_mb": 1024})["persist_cap_mb"] == 1024


def test_a_save_that_runs_too_long_reads_stalled_with_where_it_is(dep, monkeypatch):
    app, d = dep
    monkeypatch.setattr(app.Deployment, "STALLED_AFTER_S", 0.02)
    entered, gate = threading.Event(), threading.Event()
    real = d.persist.mirror

    def slow(*a, progress=None, **k):
        progress("copying files", 5, 100)
        entered.set()
        assert gate.wait(10)
        return real(*a, progress=progress, **k)
    monkeypatch.setattr(d.persist, "mirror", slow)
    write(app, "data/k2.json")
    d.mark_dirty()
    t = threading.Thread(target=d.sync, daemon=True)
    t.start()
    try:
        assert entered.wait(10)
        wait_until(lambda: d.save_status()["state"] == "stalled", timeout_s=5)
        sv = d.save_status()
        assert sv["state"] == "stalled", sv
        assert "has not finished" in sv["reason"] and "copying files" in sv["reason"]
        assert sv["save_running"]["done"] == 5 and sv["save_running"]["total"] == 100
        assert sv["line"].startswith("Saving is stalled")
        run_loop(d, 5.0, until=lambda: notes(app).get("save", {}).get("state") == "behind")
        got = notes(app)["save"]
        assert got["state"] == "behind" and "stalled" in got["reason"]
    finally:
        gate.set()
        t.join(10)
    assert d.save_status()["state"] == "saving" and "save_running" not in d.save_status()


def test_a_slow_save_is_published_whole_before_retiring_the_previous_snapshot(dep, monkeypatch):
    app, d = dep
    real = d.persist._copy
    monkeypatch.setattr(d.persist, "_copy", lambda *a: (d.stop.wait(0.005), real(*a)))
    for i in range(12):
        write(app, f"data/v/{i}.json")
    commits = app.data_vol.commits
    rep = d.sync()
    assert not rep.get("stopped") and rep["copied"] == 12
    assert app.data_vol.commits == commits + SAVE_COMMITS
    assert all(f"data/v/{i}.json" in app.data_vol.committed for i in range(12))
    assert d.save_status()["state"] == "saving"


@pytest.mark.parametrize("newer_edit", [False, True])
def test_shutdown_lets_a_running_save_finish_unless_a_newer_edit_overtook_it(dep, monkeypatch, newer_edit):
    app, d = dep
    real = d.persist._copy
    mid = threading.Event()
    calls = [0]

    def paced_copy(*a):
        calls[0] += 1
        if calls[0] >= 3 and not d.stop.is_set():
            mid.set()
            d.stop.wait(0.05)
        return real(*a)
    monkeypatch.setattr(d.persist, "_copy", paced_copy)
    for i in range(40):
        write(app, f"data/v/{i}.json")
    notes_ = []

    class Lease:
        def release(self, note=None):
            notes_.append(note)
    d.lease = Lease()
    commits = app.data_vol.commits
    t = threading.Thread(target=d.sync, daemon=True)
    t.start()
    assert mid.wait(10)                              # mid-save, holding the lock
    if newer_edit:
        write(app, "data/v/newer.json")
        d.mark_dirty()
    t0 = time.time()
    d.shutdown()
    assert time.time() - t0 < 10, "the exit handler has 30 s"
    t.join(10)
    assert app.data_vol.commits == commits + SAVE_COMMITS, "one of the two saves committed, and only once"
    assert all(f"data/v/{i}.json" in app.data_vol.committed for i in range(40))
    assert ("data/v/newer.json" in app.data_vol.committed) == newer_edit
    assert notes_ == [{"final_save": "ok"}]
    assert newer_edit or calls[0] == 40, "the save that already had every edit was not made again"


def test_a_studio_whose_restore_failed_leaves_the_saved_copy_as_it_is(dep, tmp_path, monkeypatch):
    app, _ = dep
    volume = Path(app.VOL)
    before = {str(p): p.read_bytes() for p in volume.rglob("*") if p.is_file()}
    monkeypatch.setattr(app, "STATE", str(tmp_path / "next"))
    d = app.Deployment("Web", False)
    d.holds_lease = lambda: True
    d.refresh_settings()
    notes_ = []

    class Lease:
        def release(self, note=None):
            notes_.append(note)
    d.lease = Lease()

    def unreadable(*args):
        raise OSError("the Volume cannot be read")
    with monkeypatch.context() as patch:
        patch.setattr(d.persist, "_copy", unreadable)
        with pytest.raises(OSError):
            d.restore()
    d.shutdown()                                     # the exit handler, with a half-restored disk
    assert {str(p): p.read_bytes() for p in volume.rglob("*") if p.is_file()} == before
    assert "not restored" in notes_[0]["final_save"]


def test_shutdown_behind_a_stuck_save_lets_the_lease_expire(dep, monkeypatch, capsys):
    app, d = dep
    monkeypatch.setattr(app.Deployment, "FINAL_BUDGET_S", 0.05)
    entered, gate = threading.Event(), threading.Event()
    real = app.data_vol.commit

    def stuck_commit():
        entered.set()
        gate.wait(30)
        return real()
    monkeypatch.setattr(app.data_vol, "commit", stuck_commit)
    notes_ = []

    class Lease:
        def release(self, note=None):
            notes_.append(note)
    d.lease = Lease()
    write(app, "data/k2.json")
    t = threading.Thread(target=d.sync, daemon=True)
    t.start()
    assert entered.wait(10)                          # stuck in the Volume's commit
    t0 = time.time()
    d.shutdown()
    assert time.time() - t0 < 5
    assert notes_ == [], "not released while the old save may still write"
    out = capsys.readouterr().out
    assert "lease left to expire" in out and "committing the Volume" in out
    assert d.stop.is_set()                           # no more beats: it goes stale
    gate.set()
    t.join(10)


def test_shutdown_stops_the_heartbeat_before_the_release(dep):
    app, d = dep
    order = []

    class Lease:
        def beat(self):
            order.append("beat")
            return True

        def release(self, note=None):
            order.append(("release", hb.is_alive()))
    d.lease = Lease()
    d.stop.clear()
    hb = d.start_heartbeat()
    d.shutdown()
    assert order[-1] == ("release", False)


class Serve:
    """A serve's process, as the exit handler sees it. ``on_stop`` runs at its SIGTERM."""

    def __init__(self, on_stop=lambda: None, stubborn=False):
        self.on_stop, self.stubborn = on_stop, stubborn
        self.signals = []

    def terminate(self):
        self.signals.append("term")
        self.on_stop()

    def kill(self):
        self.signals.append("kill")
        self.stubborn = False

    def wait(self, timeout=None):
        if self.stubborn:
            time.sleep(timeout)
            raise subprocess.TimeoutExpired("serve", timeout)


class NotedLease:
    def __init__(self):
        self.notes = []

    def release(self, note=None):
        self.notes.append(note)


def test_the_exit_saves_the_edit_before_it_waits_for_a_serve(dep, monkeypatch):
    app, d = dep
    d.lease = NotedLease()
    monkeypatch.setattr(app.Deployment, "SERVE_STOP_S", 0.3)
    write(app, "data/k2.json", b"the newest edit")
    seen = {}

    def at_signal():
        seen["on the mount"] = on_volume(app, "data/k2.json")
    serve = Serve(at_signal, stubborn=True)
    real = serve.wait

    def wait(timeout=None):
        seen.setdefault("committed", app.data_vol.committed.get("data/k2.json"))
        return real(timeout)
    serve.wait = wait
    d.procs["kscope"] = serve
    d.shutdown()
    assert seen == {"on the mount": True, "committed": b"the newest edit"}
    assert serve.signals == ["term", "kill"] and d.lease.notes == [{"final_save": "ok"}]


def test_the_exit_also_saves_what_a_serve_writes_as_it_closes(dep):
    app, d = dep
    d.lease = NotedLease()
    write(app, "data/k2.json", b"edit")
    d.procs["kscope"] = Serve(lambda: write(app, "data/last_run.json", b"run"))
    d.shutdown()
    assert app.data_vol.committed["data/k2.json"] == b"edit"
    assert app.data_vol.committed["data/last_run.json"] == b"run"
    assert d.lease.notes == [{"final_save": "ok"}]


def test_a_first_exit_save_that_is_overtaken_leaves_its_time_to_the_next(dep, monkeypatch):
    """A file is deleted and another edited while the first save copies. The save after it takes both. No
    copy with only the deletion is made between them."""
    app, d = dep
    d.lease = NotedLease()
    edited = write(app, "data/k2.json", b"first")
    os.unlink(os.path.join(app.STATE, "data/k1.json"))
    real, carried = d.persist._copy, []

    def copy(src, target, mtime=None):
        real(src, target, mtime)
        if src == edited and Path(edited).read_bytes() == b"first":
            Path(edited).write_bytes(b"the newest edit")
    monkeypatch.setattr(d.persist, "_copy", copy)
    carry = d.persist.carry_deletes
    monkeypatch.setattr(d.persist, "carry_deletes", lambda *a, **k: (carried.append(1), carry(*a, **k))[1])
    d.shutdown()
    assert app.data_vol.committed["data/k2.json"] == b"the newest edit"
    assert "data/k1.json" not in app.data_vol.committed
    assert not carried and d.lease.notes == [{"final_save": "ok"}]


def test_the_lease_is_kept_while_the_mount_holds_an_uncommitted_copy(dep, monkeypatch, capsys):
    app, d = dep
    d.lease = NotedLease()
    monkeypatch.setattr(app.Deployment, "FINAL_RETRY_S", (0.01,))
    monkeypatch.setattr(app.Deployment, "FINAL_BUDGET_S", 1)
    app.data_vol.fails = 99
    write(app, "data/k2.json")
    d.shutdown()
    assert d.lease.notes == [], "Modal may still write this mount, so no other container may start on it yet"
    out = capsys.readouterr().out
    assert "lease left to expire" in out and "Volume busy" in out and d.stop.is_set()


def test_a_hung_heartbeat_does_not_hold_the_exit(dep, monkeypatch):
    app, d = dep
    d.lease = NotedLease()
    monkeypatch.setattr(app.Deployment, "FINAL_BUDGET_S", 1)
    gate = threading.Event()
    d._heartbeat_thread = threading.Thread(target=gate.wait, daemon=True)
    d._heartbeat_thread.start()
    write(app, "data/k2.json", b"edit")
    started = time.time()
    try:
        d.shutdown()
    finally:
        gate.set()
    assert time.time() - started < 5 and app.data_vol.committed["data/k2.json"] == b"edit"
    assert d.lease.notes == []


def test_a_save_removes_what_a_killed_container_left_half_made_but_never_before_the_edits(dep, monkeypatch):
    app, d = dep
    left = Path(app.VOL, SAVED + ".candidate-" + "0" * 32)
    other = Path(app.VOL, SAVED + ".candidate-notes")
    for folder in (left, other):
        folder.mkdir()
        (folder / "deleted_kernel.cu").write_text("bytes of a deleted kernel")
    d.lease = NotedLease()
    write(app, "data/k2.json", b"edit")
    d.sync()
    assert not left.exists() and other.exists(), "only a save's own folders go"
    assert app.data_vol.commits == 1 + SAVE_COMMITS and d.save_status()["state"] == "saving"
    left.mkdir()
    write(app, "data/k3.json", b"edit")
    seen, real = [], d.persist.remove_leftovers
    monkeypatch.setattr(d.persist, "remove_leftovers",
                        lambda *a: (seen.append(app.data_vol.committed.get("data/k3.json")), real(*a))[1])
    d.shutdown()
    assert seen == [b"edit"] and not left.exists()
    left.mkdir()                                       # a new container's first save looks, though nothing changed
    after = app.Deployment("Web", False)
    after.holds_lease = lambda: True
    after.refresh_settings()
    after.sync()
    assert not left.exists()


def test_an_exit_out_of_time_leaves_a_copy_that_the_next_start_restores(dep, tmp_path, monkeypatch):
    """The commit of the edit uses up the time. The older copy then stays beside the new one, and the next
    start removes it and restores the edit."""
    app, d = dep
    d.lease = NotedLease()
    write(app, "data/k2.json", b"edit")
    commit = app.data_vol.commit

    def slow():
        commit()
        d._closing -= d.FINAL_BUDGET_S
    monkeypatch.setattr(app.data_vol, "commit", slow)
    d.shutdown()
    assert Path(app.VOL, SAVED + ".previous").is_dir()
    monkeypatch.setattr(app.data_vol, "commit", commit)
    monkeypatch.setattr(app, "STATE", str(tmp_path / "next"))
    after = app.Deployment("Web", False)
    after.holds_lease = lambda: True
    after.refresh_settings()
    after.restore()
    assert Path(app.STATE, "data/k2.json").read_bytes() == b"edit"
    assert not Path(app.VOL, SAVED + ".previous").exists()


def test_the_exit_saves_on_a_volume_that_refuses_hard_links(dep, monkeypatch):
    app, d = dep
    d.lease = NotedLease()

    def refused(*args, **kwargs):
        raise PermissionError(1, "Operation not permitted")
    monkeypatch.setattr(os, "link", refused)
    write(app, "data/k2.json", b"edit")
    d.shutdown()
    assert app.data_vol.committed["data/k2.json"] == b"edit" and "data/k1.json" in app.data_vol.committed
    assert d.lease.notes == [{"final_save": "ok"}]


def test_a_stopping_studio_takes_no_new_request(dep):
    _app_module, d = dep
    hooks = d.hooks()
    assert hooks.unavailable() is None
    d._closing = time.time()
    assert "stopping" in hooks.unavailable()


def test_a_retiring_studio_keeps_saving_while_it_holds_the_lease(dep):
    app, d = dep
    d.retiring = True
    write(app, "data/k2.json", b"edit")
    d.mark_dirty()
    t = threading.Thread(target=d._save_loop, daemon=True)
    t.start()
    try:
        wait_until(lambda: app.data_vol.committed.get("data/k2.json") == b"edit", timeout_s=10)
    finally:
        d.stop.set()
        t.join(5)


def test_a_save_waits_a_bounded_time_for_another_one(dep, monkeypatch):
    app, d = dep
    monkeypatch.setattr(app.Deployment, "SYNC_LOCK_WAIT_S", 0.2)
    with d.sync_lock:
        rep = d.sync()
    assert "holds the save" in rep["refused"] and d.dirty.is_set()


def test_the_saved_copy_usage_and_explicit_delete_cover_pre_cutover_archives(dep):
    app, d = dep
    from pathlib import Path
    archive = Path(app.VOL) / "kscope.before-20261025T120000Z"
    (archive / "data/store").mkdir(parents=True)
    (archive / "data/store/old.db").write_bytes(b"old private rows")
    (archive / "work/k").mkdir(parents=True)
    (archive / "work/k/source.cu").write_bytes(b"private source")
    native = Path(app.VOL) / "kscope-items-v2"
    expected = sum(p.stat().st_size for root in (native, archive) for p in root.rglob("*") if p.is_file())
    assert d.status()["volume"]["used_bytes"] == expected
    d.delete_saved({"confirm": "delete the saved copy"})
    assert not list(p for p in archive.rglob("*") if p.is_file())
    assert d.status()["volume"]["used_bytes"] == 0


def test_snapshot_retirement_cannot_commit_after_a_real_lease_takeover(dep, monkeypatch):
    import lease
    app, deployment = dep
    app.data_vol.fails = 1
    write(app, 'data/new.json')
    deployment.sync()
    previous = Path(app.VOL, 'kscope-items-v2.previous')
    assert previous.is_dir()
    clock = [100.0]
    store = FakeDict()
    old = lease.Lease(store, 'old', 45, clock=lambda: clock[0])
    new = lease.Lease(store, 'new', 45, clock=lambda: clock[0])
    assert old.try_acquire() is None
    deployment.lease = old
    deployment.holds_lease = app.Deployment.holds_lease.__get__(deployment)
    original = deployment.persist._check_promoted
    def slow(path):                           # the check reads every saved file's size, which can take seconds
        original(path)
        clock[0] += 46
        assert new.try_acquire() is None
    monkeypatch.setattr(deployment.persist, '_check_promoted', slow)
    attempts = app.data_vol.tries
    assert deployment._commit_snapshot(False) is None, "the edit itself was committed before the takeover"
    # Modal publishes what this container does to its mount, so the older copy must still have its name too
    assert previous.is_dir() and not list(Path(app.VOL).glob("*.candidate-*"))
    assert deployment._retire_due and not deployment._removal_pending
    assert old.lost() and not old.fresh()
    assert app.data_vol.tries == attempts + 1, 'only the edit itself was committed'
    assert deployment.fenced


@pytest.mark.parametrize("exit_state", ["finished", "busy", "shutdown", "lease"])
def test_wait_for_an_overlapping_edit_only_before_the_bounded_retry(dep, monkeypatch, exit_state):
    app, d = dep
    hooks = d.hooks()
    path = Path(write(app, "data/edit.json", b"first"))
    original = d.persist._copy
    copies = []

    def edit(src, target, mtime):
        original(src, target, mtime)
        if src == str(path):
            copies.append(path.read_bytes())
            if len(copies) == 1:
                hooks.on_mutation_start()
                path.write_bytes(b"draft")

    monkeypatch.setattr(d.persist, "_copy", edit)
    entered = threading.Event()
    wait = d._mutations_drained.wait_for

    def paused(condition, timeout):
        assert 0 <= timeout <= d.EDIT_RETRY_WAIT_S
        entered.set()
        return wait(condition, timeout)

    monkeypatch.setattr(d._mutations_drained, "wait_for", paused)
    if exit_state == "busy":
        monkeypatch.setattr(d, "EDIT_RETRY_WAIT_S", 0)
    reports = []
    thread = threading.Thread(target=lambda: reports.append(d.sync()), daemon=True)
    thread.start()
    assert entered.wait(5)
    if exit_state == "busy":
        thread.join(5)
        assert not thread.is_alive()
    else:
        assert not reports
        path.write_bytes(b"final")
        if exit_state == "shutdown":
            d._closing = time.time()
        elif exit_state == "lease":
            d.holds_lease = lambda: False
    hooks.on_mutation_done()
    thread.join(5)
    assert not thread.is_alive()
    (report,) = reports
    if exit_state in ("shutdown", "lease"):
        assert report.get("failed") or report.get("refused")
        assert copies == [b"first"] and "data/edit.json" not in app.data_vol.committed
    else:
        expected = b"draft" if exit_state == "busy" else b"final"
        assert report["changed"] and report["source_retries"] == 1
        assert copies == [b"first", expected]
        assert app.data_vol.committed["data/edit.json"] == expected


def test_the_save_delay_starts_when_a_long_edit_finishes(dep, monkeypatch):
    # An idle studio can spend several seconds building before the first edit
    # completes. Neither the previous save nor the request start is its age.
    app, d = dep
    saved = []
    monkeypatch.setattr(d, "sync", lambda: saved.append("saved"))
    d.last_activity = d._synced_at = time.time() - 100
    d.mark_dirty()
    end = d._dirty_since
    d._save_tick(end + 0.1)
    assert not saved
    d._save_tick(end + d.persist.IDLE_S + 0.1)
    assert saved == ["saved"]


def test_the_last_edit_moves_the_quiet_window_but_keeps_the_deadline(dep, monkeypatch):
    app, d = dep
    saved = []
    monkeypatch.setattr(d, "sync", lambda: saved.append("saved"))
    now = time.time()
    d.last_activity = d._synced_at = now - 10
    d._dirty_since = now - 4
    d.mark_dirty()
    d._save_tick(now + 0.1)
    assert not saved
    assert d._dirty_since == now - 4
    due = d._dirty_since + d.persist.MAX_INTERVAL_S
    d._last_change_at = due               # a steady stream of edits
    d._save_tick(due - 0.1)
    assert not saved
    d._save_tick(due + 0.1)
    assert saved == ["saved"]


def test_overlapping_builds_defer_idle_saves_but_keep_the_deadline(dep, monkeypatch):
    app, d = dep
    saved = []
    monkeypatch.setattr(d, "sync", lambda: saved.append("save"))
    now = time.time()
    d._synced_at = d.last_activity = now - 10
    d.mark_dirty()
    first = d._dirty_since
    first_build, next_build = d.hooks(), d.hooks()
    first_build.on_mutation_start()
    next_build.on_mutation_start()
    d._save_tick(now + d.persist.IDLE_S + 0.5)
    assert not saved
    first_build.on_mutation_done()
    d._save_tick(now + d.persist.IDLE_S + 1.0)
    assert not saved
    assert d._dirty_since == first
    next_build.on_mutation_done()
    d._save_tick(d._last_change_at + 0.1)
    assert not saved
    d._save_tick(d._last_change_at + d.persist.IDLE_S + 0.2)
    assert saved == ["save"]
    # A single slow request cannot postpone unrelated edits indefinitely.
    next_build.on_mutation_start()
    d._synced_at = first - 1
    d._save_tick(first + d.persist.MAX_INTERVAL_S + 0.1)
    assert saved == ["save", "save"]
    next_build.on_mutation_done()


def test_the_save_delay_does_not_postpone_a_failed_commit_retry(dep, monkeypatch):
    app, d = dep
    saved = []
    monkeypatch.setattr(d, "sync", lambda: saved.append("saved"))
    d.mark_dirty()
    now = d._dirty_since
    d._retry_at = now + 0.25
    d._save_tick(now + 0.1)
    assert not saved
    d._save_tick(now + 0.3)
    assert saved == ["saved"]


def test_an_open_page_does_not_put_off_the_save(dep, monkeypatch):
    """It asks for news every second, which changes nothing."""
    _app, d = dep
    saved, hooks = [], d.hooks()
    monkeypatch.setattr(d, "sync", lambda: saved.append("saved"))
    d._synced_at = time.time() - 100
    d.mark_dirty()
    for second in range(1, 4):
        hooks.on_request()
        d.last_activity = d._last_change_at + second
        d._save_tick(d._last_change_at + second + 0.1)
    assert saved


def test_a_late_lease_is_not_asked_every_second(dep, monkeypatch):
    _app, d = dep
    d.holds_lease = lambda: False
    d.mark_dirty()
    start = d._last_change_at + 3
    asked, real = [], d.sync
    monkeypatch.setattr(d, "sync", lambda: asked.append(1) or real())
    for second in range(11):
        d._save_tick(start + second)
    assert len(asked) == 3 and d.save_status()["state"] == "frozen"


def test_a_change_that_the_look_finds_is_saved_at_once(dep, monkeypatch):
    """A long build reports nothing while it runs, so its files may be as old as the look before this one."""
    app, d = dep
    d.hooks().on_mutation_start()
    now = time.time()
    d._looked_at = d._synced_at = now - 21
    write(app, "data/k2.json", b"a shard")
    d._save_tick(now)
    assert app.data_vol.committed["data/k2.json"] == b"a shard"


def test_a_look_that_fails_is_said(dep, monkeypatch):
    _app, d = dep
    monkeypatch.setattr(d.persist, "select", lambda *a, **k: (_ for _ in ()).throw(OSError(5, "Input/output error")))
    d._looked_at = d._synced_at = time.time() - 21
    with pytest.raises(OSError):
        d._save_tick(time.time())
    sv = d.save_status()
    assert sv["state"] == "behind" and "Input/output" in sv["reason"] and not sv["overtaken"]


def test_a_real_failure_stands_until_a_save_works(dep, monkeypatch):
    """A newer edit can overtake a retry before it reaches the file that fails. Nothing was saved by that."""
    app, d = dep
    edited, real, fault = write(app, "data/k2.json", b"0"), d.persist._copy, ["full"]

    def copy(src, target, mtime=None):
        if src == edited and fault == ["full"]:
            raise OSError(28, "No space left on device")
        real(src, target, mtime)
        if src == edited and fault == ["edit"]:
            write(app, "data/k2.json", os.urandom(8))
    monkeypatch.setattr(d.persist, "_copy", copy)
    for fault[0] in ("full", "edit"):
        d.sync()
        assert d.save_status()["state"] == "behind" and notes(app)["save"]["overtaken"] is False
    fault[0] = None
    d.sync()
    assert d.save_status()["state"] == "saving"


def test_a_pass_with_saving_off_is_no_good_save(dep):
    app, d = dep
    good = d._last_good_at
    d.settings = dict(d.settings, persist_mode="off")
    write(app, "data/k2.json")
    d.mark_dirty()
    d.sync()
    assert d._last_good_at == good == d._lease_facts()["saved_at"]


def test_older_copies_that_could_not_go_are_no_unsaved_work(dep, monkeypatch):
    app, d = dep
    d.lease = NotedLease()
    good, real = d._last_good_at, app.data_vol.commit
    tries = []

    def commit():
        tries.append(1)
        if len(tries) == 2:
            raise RuntimeError("commit failed: Volume busy")
        real()
    monkeypatch.setattr(app.data_vol, "commit", commit)
    write(app, "data/k2.json", b"edit")
    assert not d.sync().get("commit_error")
    assert app.data_vol.committed["data/k2.json"] == b"edit" and d._last_good_at > good
    assert d.save_status()["state"] == "saving" and not d.save_status()["commit_pending"]
    d._synced_at = d._looked_at = time.time() - 21              # nothing changes, and the next look removes them
    d._last_change_at = time.time() - 21
    d._save_tick(time.time())
    assert len(tries) == 3 and not d._retire_due and not d._removal_pending


def test_a_failed_save_counts_only_what_changed(dep, monkeypatch):
    """A version 1 Volume refuses hard links, so every file is copied again and the copy is thrown away."""
    app, d = dep
    for n in range(20):
        write(app, f"data/n{n}.json")
    d.sync()
    monkeypatch.setattr(os, "link", lambda *a, **k: (_ for _ in ()).throw(PermissionError(1, "refused")))
    changed, real = write(app, "work/k/z.cu", b"12345"), d.persist._copy

    def copy(src, target, mtime=None):
        if src == changed:
            raise OSError(28, "No space left on device")
        real(src, target, mtime)
    monkeypatch.setattr(d.persist, "_copy", copy)
    d.sync()
    sv = d.save_status()
    assert sv["unsaved_files"] == 1 and sv["unsaved_bytes"] == 5


def test_a_deletion_does_not_take_the_place_of_the_immediate_retry(dep, monkeypatch):
    from lineinfo_split import items
    app, d = dep
    items.heads.claim(f"{app.STATE}/data", "gone")
    d.sync()
    edited, real, carried = write(app, "data/k2.json", b"first"), d.persist._copy, []
    items.retire_kernels(f"{app.STATE}/data", ["gone"], paths=[])

    def copy(src, target, mtime=None):
        real(src, target, mtime)
        if src == edited and Path(edited).read_bytes() == b"first":
            Path(edited).write_bytes(b"second")
    monkeypatch.setattr(d.persist, "_copy", copy)
    carry = d.persist.carry_deletes
    monkeypatch.setattr(d.persist, "carry_deletes", lambda *a, **k: (carried.append(1), carry(*a, **k))[1])
    assert d.sync()["source_retries"] == 1
    assert app.data_vol.committed["data/k2.json"] == b"second" and not carried


@pytest.mark.parametrize("fault", ["a late lease", "a full disk", "a failed commit"])
def test_the_exit_tries_again_while_it_has_time(dep, monkeypatch, fault):
    app, d = dep
    d.lease = NotedLease()
    monkeypatch.setattr(app.Deployment, "FINAL_RETRY_S", ())
    write(app, "data/k2.json", b"edit")
    passes = time.time() + 2.5
    if fault == "a late lease":
        d.holds_lease = lambda: time.time() > passes
    elif fault == "a full disk":
        real = d.persist._copy

        def copy(src, target, mtime=None):
            if time.time() < passes:
                raise OSError(28, "No space left on device")
            real(src, target, mtime)
        monkeypatch.setattr(d.persist, "_copy", copy)
    else:
        app.data_vol.fails = 3
    d.shutdown()
    assert app.data_vol.committed["data/k2.json"] == b"edit" and d.lease.notes == [{"final_save": "ok"}]


def test_an_exit_killed_during_its_second_save_keeps_what_the_first_one_saved(dep, tmp_path, monkeypatch):
    app, d = dep
    d.lease = NotedLease()
    write(app, "data/k2.json", b"the newest edit")
    rename, saved = os.rename, os.path.join(app.VOL, SAVED)

    def killed(source, target):
        if d._serves_gone and str(target) == saved:
            raise KeyboardInterrupt
        return rename(source, target)
    d.procs["kscope"] = Serve(lambda: write(app, "data/last_run.json", b"run"))
    with monkeypatch.context() as patch:
        patch.setattr(d.persist.os, "rename", killed)
        with pytest.raises(KeyboardInterrupt):
            d.shutdown()
    monkeypatch.setattr(app, "STATE", str(tmp_path / "next"))
    after = app.Deployment("Web", False)
    after.holds_lease = lambda: True
    after.refresh_settings()
    after.restore()
    assert Path(app.STATE, "data/k2.json").read_bytes() == b"the newest edit"


@pytest.mark.parametrize("first", [True, False])
@pytest.mark.parametrize("damaged,left", [("data/k2.json", b"the"), ("snapshot.json", b"{"), ("snapshot.json", None)])
def test_a_copy_cut_off_by_its_commit_is_said_and_written_again(dep, monkeypatch, first, damaged, left):
    """Also a first copy, which has no older one beside it, and one whose own record is cut off or gone."""
    app, d = dep
    if first:
        import shutil
        shutil.rmtree(os.path.join(app.VOL, SAVED))
    write(app, "data/k2.json", b"the whole edit")
    commit, cut = app.data_vol.commit, []

    def cutting():
        commit()
        if not cut:
            cut.append(1)
            if left is None:
                Path(app.VOL, SAVED, damaged).unlink()
            else:
                Path(app.VOL, SAVED, damaged).write_bytes(left)
    monkeypatch.setattr(app.data_vol, "commit", cutting)
    assert "not whole" in d.sync()["commit_error"]
    assert d.save_status()["state"] == "behind"
    assert not d.sync().get("commit_error") and d.save_status()["state"] == "saving"
    assert app.data_vol.committed["data/k2.json"] == b"the whole edit"


def test_a_new_container_makes_room_before_its_first_copy(dep, monkeypatch):
    """What a killed container left can fill the Volume, and then no new copy could start."""
    app, _d = dep
    left = Path(app.VOL, SAVED + ".candidate-" + "0" * 32)
    left.mkdir()
    after = app.Deployment("Web", False)
    after.holds_lease = lambda: True
    after.refresh_settings()
    makedirs = os.makedirs

    def full(path, *a, **k):
        if ".candidate-" in str(path) and left.exists():
            raise OSError(28, "No space left on device")
        return makedirs(path, *a, **k)
    monkeypatch.setattr(after.persist.os, "makedirs", full)
    write(app, "data/k2.json", b"edit")
    assert after.sync()["changed"] and app.data_vol.committed["data/k2.json"] == b"edit"


def test_a_removal_that_fails_is_tried_again(dep, monkeypatch):
    """An older copy holds the bytes of kernels that somebody deleted since."""
    app, d = dep
    with monkeypatch.context() as patch:
        patch.setattr(d.persist, "_remove_tree", lambda *a: None)
        write(app, "data/k2.json", b"edit")
        d.sync()
        assert d._retire_due and list(Path(app.VOL).glob(SAVED + ".candidate-*"))
        assert d.save_status()["state"] == "saving"
    d.sync()
    assert not d._retire_due and not list(Path(app.VOL).glob(SAVED + ".candidate-*"))


def test_a_stop_does_not_wait_for_older_copies_to_be_removed(dep, monkeypatch):
    """The exit needs its time for the newest edit, and the next start can remove them."""
    app, d = dep
    write(app, "data/k2.json", b"edit")
    remove, commits = d.persist._remove_tree, app.data_vol.tries

    def stopped_meanwhile(root, stop=None):
        d._closing = time.time()
        remove(root, stop)
    with monkeypatch.context() as patch:
        patch.setattr(d.persist, "_remove_tree", stopped_meanwhile)
        assert not d.sync().get("commit_error")
    assert app.data_vol.committed["data/k2.json"] == b"edit" and app.data_vol.tries == commits + 1
    left, = Path(app.VOL).glob(SAVED + ".candidate-*")
    assert any(p.is_file() for p in left.rglob("*")), "not one file was removed after the stop"
    assert d._removal_pending and d._retire_due and not Path(app.VOL, SAVED + ".previous").exists()


def test_the_exit_commits_a_removal_that_the_stop_cut_off_and_gives_its_lease_back(dep, monkeypatch):
    """Everything is saved, so the next start must not wait for the lease, nor tell of lost work."""
    app, d = dep
    d.lease = NotedLease()
    write(app, "data/k2.json", b"edit")
    remove = d.persist._remove_tree

    def stopped_meanwhile(root, stop=None):
        d._closing = time.time()
        remove(root, stop)
    with monkeypatch.context() as patch:
        patch.setattr(d.persist, "_remove_tree", stopped_meanwhile)
        d.sync()
    assert d._removal_pending
    commits = app.data_vol.tries
    monkeypatch.setattr(app.Deployment, "FINAL_BUDGET_S", app.Deployment.RETIRE_S - 1)      # too little for more removals
    d.shutdown()
    assert app.data_vol.tries == commits + 1 and d.lease.notes == [{"final_save": "ok"}]


@pytest.mark.parametrize("leftover", [False, True])
def test_a_stop_before_the_removal_leaves_the_exit_nothing_to_commit(dep, monkeypatch, leftover):
    """Otherwise the exit could not give its lease back, and the next start would tell of lost work."""
    app, d = dep
    write(app, "data/k2.json", b"edit")
    check, commits = d.persist._check_promoted, app.data_vol.tries
    older = Path(app.VOL, SAVED + ".candidate-" + "0" * 32)

    def stopped_meanwhile(vol):
        check(vol)
        if leftover:
            older.mkdir()
            (older / "part").write_bytes(b"x")
        d._closing = time.time()
    with monkeypatch.context() as patch:
        patch.setattr(d.persist, "_check_promoted", stopped_meanwhile)
        assert not d.sync().get("commit_error")
    assert app.data_vol.committed["data/k2.json"] == b"edit" and app.data_vol.tries == commits + 1
    assert Path(app.VOL, SAVED + ".previous").is_dir() and (older / "part").exists() is leftover
    assert d._retire_due and not d._removal_pending and not d._commit_pending


def test_a_stop_does_not_wait_for_an_older_commit_of_a_running_save(dep, monkeypatch):
    app, d = dep
    app.data_vol.fails = 1
    edited = write(app, "data/k2.json", b"older")
    d.sync()
    tries, real = app.data_vol.tries, d.persist._copy
    Path(edited).write_bytes(b"newer")

    def copy(src, target, mtime=None):
        real(src, target, mtime)
        if src == edited:
            Path(edited).write_bytes(b"newest")
            d._closing = time.time()
    monkeypatch.setattr(d.persist, "_copy", copy)
    d.sync()
    assert app.data_vol.tries == tries and d._commit_pending


@pytest.mark.parametrize("when", ["a file being copied", "a file copied before", "a run while files are copied",
                                  "a run while they are listed"])
def test_a_deletion_during_a_save_is_a_newer_edit_and_no_failure(dep, monkeypatch, when):
    from lineinfo_split import items
    app, d = dep
    data = f"{app.STATE}/data"
    items.heads.claim(data, "k")
    items.publish(data, "run", "r1", {}, {"out.txt": b"a run"}, kernel="k")
    files = write(app, "data/a.json", b"one"), write(app, "data/b.json", b"two")
    real, erasing, copied, done = d.persist._copy, items.erasing, [], []

    def go(file=None):
        if not done:
            done.append(1)
            os.unlink(file) if file else items.remove(data, [("run", "r1")])

    def copy(src, target, mtime=None):
        real(src, target, mtime)
        if src in files:
            copied.append(src)
        if when == "a file being copied" and copied:
            go(copied[0])
        elif when == "a file copied before" and len(copied) == 2:
            go(copied[0])
        elif when == "a run while files are copied" and copied:
            go()
    if when == "a run while they are listed":
        monkeypatch.setattr(items, "erasing", lambda *a: (go(), erasing(*a))[1])
    else:
        monkeypatch.setattr(d.persist, "_copy", copy)
    report = d.sync()
    assert done and report["source_retries"] == 1 and report["changed"] and not report["failed"], report
    assert d.save_status()["counts"]["copy_failures"] == 0 and d.save_status()["state"] == "saving"


def test_the_exit_spends_no_time_on_an_older_commit_before_the_newest_edit(dep, monkeypatch):
    app, d = dep
    d.lease = NotedLease()
    app.data_vol.fails = 1
    edited = write(app, "data/k2.json", b"older")
    d.sync()
    Path(edited).write_bytes(b"newer")
    real, order, commit = d.persist._copy, [], app.data_vol.commit

    def copy(src, target, mtime=None):
        real(src, target, mtime)
        if src == edited:
            order.append(Path(edited).read_bytes())
            if order == [b"newer"]:
                Path(edited).write_bytes(b"newest")
    monkeypatch.setattr(d.persist, "_copy", copy)
    monkeypatch.setattr(app.data_vol, "commit", lambda: (order.append("commit"), commit())[1])
    d.shutdown()
    assert order[:3] == [b"newer", b"newest", "commit"]
    assert app.data_vol.committed["data/k2.json"] == b"newest" and d.lease.notes == [{"final_save": "ok"}]


@pytest.mark.parametrize("mode", ["full", "off"])
def test_a_deletion_of_the_saved_copy_that_was_cut_off_does_not_stop_later_saves(dep, monkeypatch, mode):
    """An open deletion used to block every save, and the next start then opened an empty studio."""
    app, d = dep
    write(app, "data/secret.json", b"goes with the deletion")
    d.sync()
    rename = os.rename

    def cut_off(*a, **k):
        raise OSError("the mount went away")
    monkeypatch.setattr(d.persist.os, "rename", cut_off)
    with pytest.raises(ValueError, match="the mount went away"):
        d.delete_saved({"confirm": "delete the saved copy"})
    monkeypatch.setattr(d.persist.os, "rename", rename)
    assert d.dirty.is_set() and d.settings["persist_mode"] == "off"
    os.unlink(os.path.join(app.STATE, "data/secret.json"))
    write(app, "data/later.json", b"made after it")
    d.settings["persist_mode"] = mode
    d.sync()
    assert not d.persist.deletion_open(os.path.join(app.VOL, SAVED))
    held = [p for p in Path(app.VOL).rglob("*") if p.is_file() and p.read_bytes() == b"goes with the deletion"]
    assert not held and app.data_vol.committed.get("data/later.json") == (b"made after it" if mode == "full" else None)


def test_a_deletion_that_never_began_leaves_saving_as_it_was(dep, monkeypatch):
    app, d = dep
    d.sync()
    before = d.settings["persist_mode"]
    real = d.persist.os.open

    def refused(path, *a, **k):
        if str(path).endswith(".deleting"):
            raise OSError("the mount refuses writes")
        return real(path, *a, **k)
    monkeypatch.setattr(d.persist.os, "open", refused)
    with pytest.raises(ValueError, match="^nothing was deleted .*refuses writes"):
        d.delete_saved({"confirm": "delete the saved copy"})
    assert before != "off" and d.settings["persist_mode"] == before
    write(app, "data/later.json", b"made after it")
    assert d.sync()["changed"] and app.data_vol.committed["data/later.json"] == b"made after it"


@pytest.mark.parametrize("fails", ["the Volume", "the Dict"])
def test_a_failed_deletion_that_leaves_saving_off_says_so(dep, monkeypatch, fails):
    app, d = dep
    d.sync()

    def breaks(*_a, **_k):
        if fails == "the Volume":
            patch.setattr(d.persist, "deletion_began", lambda vol: (_ for _ in ()).throw(OSError(5, "no answer")))
        else:
            patch.setattr(app, "write_settings", lambda change: (_ for _ in ()).throw(ConnectionError("no answer")))
        raise OSError(5, "Input/output error")
    with monkeypatch.context() as patch:
        patch.setattr(d.persist, "delete_saved", breaks)
        with pytest.raises(ValueError, match="saving is off"):
            d.delete_saved({"confirm": "delete the saved copy"})
    assert d.settings["persist_mode"] == "off" and Path(app.VOL, SAVED).is_dir()


def test_a_newest_edit_whose_copy_failed_once_comes_before_an_older_commit_at_the_exit(dep, monkeypatch):
    app, d = dep
    d.lease = NotedLease()
    app.data_vol.fails = 1
    edited = write(app, "data/k2.json", b"older")
    d.sync()
    Path(edited).write_bytes(b"newer")
    real, order, commit = d.persist._copy, [], app.data_vol.commit

    def copy(src, target, mtime=None):
        if src == edited:
            order.append("copy")
            if len(order) == 1:
                raise OSError(5, "Input/output error")
        real(src, target, mtime)
    monkeypatch.setattr(d.persist, "_copy", copy)
    monkeypatch.setattr(app.data_vol, "commit", lambda: (order.append("commit"), commit())[1])
    d.shutdown()
    assert order[:3] == ["copy", "copy", "commit"]
    assert app.data_vol.committed["data/k2.json"] == b"newer" and d.lease.notes == [{"final_save": "ok"}]


def test_a_full_volume_after_a_failed_commit_does_not_stop_later_saves(dep, monkeypatch):
    """Two copies fill it, so no third can start until the commit is tried again and the older one goes."""
    app, d = dep
    write(app, "data/k2.json", b"first edit")
    app.data_vol.fails = 1
    assert "Volume busy" in d.sync()["commit_error"]
    makedirs = os.makedirs

    def full(path, *a, **k):
        if ".candidate-" in str(path) and os.path.isdir(os.path.join(app.VOL, SAVED + ".previous")):
            raise OSError(28, "No space left on device")
        return makedirs(path, *a, **k)
    monkeypatch.setattr(d.persist.os, "makedirs", full)
    write(app, "data/k3.json", b"second edit")
    d.sync()
    assert d.save_status()["state"] == "behind" and app.data_vol.committed["data/k2.json"] == b"first edit"
    assert d.sync()["changed"] and app.data_vol.committed["data/k3.json"] == b"second edit"
    assert d.save_status()["state"] == "saving"


def test_a_new_copy_that_cannot_be_read_back_is_no_good_save_yet(dep, monkeypatch):
    app, d = dep
    good = d._last_good_at
    write(app, "data/k2.json", b"edit")

    def unreadable(vol):
        raise OSError(5, "Input/output error")
    with monkeypatch.context() as patch:
        patch.setattr(d.persist, "_check_promoted", unreadable)
        assert "not checked yet" in d.sync()["commit_error"]
        assert d._last_good_at == good and d.save_status()["state"] == "behind"
        with contextlib.suppress(OSError):
            d.sync()
        assert d._last_good_at == good and d.save_status()["state"] == "behind"
    assert not d.sync().get("commit_error") and d.save_status()["state"] == "saving"
    assert app.data_vol.committed["data/k2.json"] == b"edit"


def test_with_saving_off_a_deletion_that_nobody_announced_is_found(dep, monkeypatch):
    """The browser went away before the answer, so no request says that the kernel is gone. A disk that fails
    meanwhile is said too."""
    from lineinfo_split import items
    app, d = dep
    data = f"{app.STATE}/data"
    items.heads.claim(data, "gone")
    write(app, "work/gone/gone.cu", b"private")
    d.sync()
    assert app.data_vol.committed["work/gone/gone.cu"] == b"private"
    d.settings = dict(d.settings, persist_mode="off")
    d.sync()
    d.dirty.clear()
    d._looked_at = 0
    d._save_tick(time.time())
    assert not d.dirty.is_set()
    items.retire_kernels(data, ["gone"], paths=[f"{app.STATE}/work/gone"])
    d._looked_at = 0
    d._save_tick(time.time())
    assert d.dirty.is_set()
    with monkeypatch.context() as patch:
        patch.setattr(d.persist, "carry_deletes", lambda *a, **k: (_ for _ in ()).throw(OSError(5, "Input/output error")))
        with contextlib.suppress(OSError):
            d.sync()
    status = d.save_status()
    assert status["state"] == "off" and "it may still hold what was deleted" in status["reason"]
    assert app._save_line(status, time.time()).startswith("Saving is off (persist_mode), and the saved copy could not")
    d.sync()
    assert "work/gone/gone.cu" not in app.data_vol.committed and d.save_status()["reason"] == "saving is off (persist_mode)"


@pytest.mark.parametrize("fails", [None, "the marker's commit", "the lease check", "the settings copy's commit"])
def test_a_deleted_saved_copy_ends_the_retry_of_the_save_before_it(dep, monkeypatch, fails):
    app, d = dep
    write(app, "data/k2.json", b"edit")
    app.data_vol.fails = 1
    d.sync()
    assert d._commit_pending and d._unproven and d.save_status()["state"] == "behind"
    settings_copy, delete, commit, commits = d.write_settings_copy, d.persist.delete_saved, app.data_vol.commit, []

    def third_fails():
        commits.append(1)
        if len(commits) == 3:
            raise OSError(5, "Input/output error")
        commit()

    def delete_then_a_late_lease(*args, **kwargs):
        deleted = delete(*args, **kwargs)
        patch.setattr(d, "holds_lease", lambda: False)
        return deleted
    with monkeypatch.context() as patch:
        if fails == "the marker's commit":
            patch.setattr(app.data_vol, "commit", third_fails)
        elif fails == "the lease check":
            patch.setattr(d.persist, "delete_saved", delete_then_a_late_lease)
        elif fails:
            patch.setattr(d, "write_settings_copy", lambda: (settings_copy(), setattr(app.data_vol, "fails", 1)))
        with pytest.raises(Exception) if fails else contextlib.nullcontext():
            d.delete_saved({"confirm": "delete the saved copy"})
    assert d._commit_pending is bool(fails)
    d.sync()
    for _ in range(3):
        status = d.save_status()
        assert status["state"] == "off" and status["reason"] == "saving is off (persist_mode)"
        assert not d._commit_pending and not d._rewrite
        d.sync()


@pytest.mark.parametrize("read", ["deletion_began", "deletion_open"])
def test_a_save_finishes_a_deletion_that_nobody_could_tell_the_state_of(dep, monkeypatch, read):
    """The trees had lost their names and the marker was gone when the commit and then the mount failed."""
    app, d = dep
    write(app, "data/k2.json", b"edit")
    app.data_vol.fails = 1
    d.sync()
    commit, commits = app.data_vol.commit, []

    def fails(vol):
        raise OSError(5, "Input/output error")

    def second_fails():
        commits.append(1)
        if len(commits) == 2:
            patch.setattr(d.persist, read, fails)
            if read == "deletion_open":               # which the first look calls too, and there it still answers
                patch.setattr(d.persist, "deletion_began", lambda vol: True)
            raise OSError(5, "Input/output error")
        commit()
    with monkeypatch.context() as patch:
        patch.setattr(app.data_vol, "commit", second_fails)
        with pytest.raises(ValueError, match="it can't be known whether the deletion began"):
            d.delete_saved({"confirm": "delete the saved copy"})
    assert list(Path(app.VOL).glob("*.candidate-*"))
    d.sync()
    d.sync()
    assert not list(Path(app.VOL).glob("*.candidate-*")) and not d._commit_pending and not d._rewrite
    assert d.save_status()["reason"] == "saving is off (persist_mode)"


def test_a_deletion_that_cannot_read_the_volume_keeps_the_retry_of_the_save_before_it(dep, monkeypatch):
    app, d = dep
    write(app, "data/k2.json", b"edit")
    app.data_vol.fails = 1
    d.sync()
    mode = d.settings["persist_mode"]

    def unreadable(real, path, *args, **kwargs):
        if str(path).startswith(app.VOL):
            raise OSError(5, "Input/output error")
        return real(path, *args, **kwargs)
    with monkeypatch.context() as patch:
        for call in ("lstat", "open"):
            patch.setattr(os, call, functools.partial(unreadable, getattr(os, call)))
        with pytest.raises(ValueError, match="nothing was deleted"):
            d.delete_saved({"confirm": "delete the saved copy"})
    assert d._commit_pending and d._unproven and Path(app.VOL, SAVED).is_dir()
    assert d.settings["persist_mode"] == mode != "off"


def test_no_deletion_of_the_saved_copy_starts_once_the_studio_stops(dep):
    _app, d = dep
    d._closing = time.time()
    with pytest.raises(ValueError, match="lease"):
        d.delete_saved({"confirm": "delete the saved copy"})
