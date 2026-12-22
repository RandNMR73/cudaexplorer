"""A hosted deployment's notes (serve/deployment_notes.py): the saved copy's warning beside every MCP reply, the
after-restart sentence beside a "not here" refusal, and what the page is told of a save that fails or of a restart
without a final save. What the page then shows is webui_js/savenotice.js's."""
from __future__ import annotations

import json
import time
from types import SimpleNamespace

import pytest

from lineinfo_split.serve import activity, deployment_notes as dn
from lineinfo_split.serve.handler_api import ApiRoutesMixin


def _write(path, **notes):
    path.write_text(json.dumps(notes))
    return str(path)


@pytest.fixture()
def notes_file(tmp_path, monkeypatch):
    f = tmp_path / "notes.json"
    monkeypatch.setenv(dn.ENV_FILE, str(f))
    return f


def test_no_file_adds_nothing(monkeypatch):
    monkeypatch.delenv(dn.ENV_FILE, raising=False)
    p = {"ok": False, "stage": "request", "error": "unknown version 'v_1'"}
    assert dn.annotate("get_version", p) is p
    monkeypatch.setenv(dn.ENV_FILE, "/nonexistent/notes.json")
    assert dn.annotate("get_version", p) is p


def test_an_unreadable_file_adds_nothing(notes_file):
    notes_file.write_text("{not json")
    p = {"ok": True, "stage": "done"}
    assert dn.annotate("status", p) is p


def test_a_warning_rides_every_reply(notes_file):
    _write(notes_file, warnings=["the saved essentials (1100 MB) are over the 1024 MB cap"])
    ok = dn.annotate("status", {"ok": True, "stage": "done", "x": 1})
    assert "1100 MB" in ok["storage_warning"] and ok["x"] == 1
    bad = dn.annotate("run", {"ok": False, "stage": "request", "error": "bad key"})
    assert "1100 MB" in bad["storage_warning"] and bad["error"] == "bad key"


def test_a_missing_thing_after_a_restart_says_what_was_lost_and_what_recreates_it(notes_file):
    now = time.time()
    _write(notes_file, warnings=[], restart={"at": now - 600, "saved_copy_newest": now - 3 * 3600})
    for code, words in (("unknown_version", "unknown version 'v_abc'"),
                        ("unknown_artifact", "no artifact 'k' in the data dir"),
                        ("unknown_patch", "unknown patch_id 3 for 'k' (recorded: [1])"),
                        ("no_reference", "no reference pinned for 'k'")):
        got = dn.annotate("get_version", {"ok": False, "stage": "request", "code": code,
                                          "error": words, "hint": "exp_tree lists versions"})
        assert "storage_warning" not in got
        assert got["hint"].startswith("exp_tree lists versions — ")
        assert "restarted" in got["hint"] and "propose_version" in got["hint"]
        assert "saved copy was as of" in got["hint"]
    # other refusals, and successes, are left alone
    other = {"ok": False, "stage": "request", "error": "'full' must be a boolean"}
    assert dn.annotate("status", other) == other
    assert dn.annotate("status", {"ok": True, "stage": "done"}) == {"ok": True, "stage": "done"}


def test_a_refusal_that_only_mentions_a_missing_thing_is_not_blamed_on_the_restart(notes_file):
    """A validation error quoting a value, and a stale launch
    that holds addresses no plan can re-point, are not lost state."""
    _write(notes_file, restart={"at": time.time() - 60, "saved_copy_newest": None})
    for words in ("'format' must be one of ['toml', 'json'] (got 'plan p not found')",
                  "launch 3 holds device address(es) no plan can re-point, at parameter byte(s) [8]",
                  "'name' (a kernel name) is required"):
        p = {"ok": False, "stage": "request", "code": "bad_request", "error": words}
        assert dn.annotate("plan", p) == p


def test_a_malformed_notes_file_never_costs_a_reply(notes_file):
    p = {"ok": False, "stage": "request", "code": "unknown_version",
         "error": "unknown version 'v_1'"}
    for bad in ('{"warnings": 1}', '{"warnings": [1, null, {"a": 2}]}',
                '{"restart": {"at": "soon", "saved_copy_newest": []}}', '{"restart": []}', '[1, 2]'):
        notes_file.write_text(bad)
        assert dn.annotate("get_version", p) == p, bad


def test_the_recovery_words_do_not_promise_the_same_id_for_an_edited_version(notes_file):
    _write(notes_file, restart={"at": time.time() - 60, "saved_copy_newest": None})
    got = dn.annotate("get_version", {"ok": False, "stage": "request", "code": "unknown_version",
                                      "error": "unknown version 'v_1'"})
    assert "SASS edit" in got["hint"] and "same version id when" in got["hint"]


def test_an_old_restart_is_not_blamed(notes_file):
    _write(notes_file, restart={"at": time.time() - 10 * 86400, "saved_copy_newest": None})
    p = {"ok": False, "stage": "request", "code": "unknown_version",
         "error": "unknown version 'v_abc'"}
    assert dn.annotate("get_version", p) == p


def test_an_absent_or_unreadable_notes_file_is_counted_and_announced_once(tmp_path, monkeypatch, caplog):
    """A deployment whose notes never arrive must not look like
    one with nothing to say. The state counts each outcome and the log names
    the failure once, not on every reply."""
    import logging
    monkeypatch.setattr(dn, "_announced", set())
    monkeypatch.setattr(dn, "_seen", {"unset": 0, "read": 0, "failed": 0, "last_error": None})
    monkeypatch.setattr(dn, "_cache", {"entry": (None, None)})
    monkeypatch.delenv(dn.ENV_FILE, raising=False)
    with caplog.at_level(logging.WARNING, logger="kscope.deployment_notes"):
        assert dn.notes() is None and dn.notes() is None
        assert dn.state()["file_set"] is False and dn.state()["unset"] == 2
        assert [r.getMessage() for r in caplog.records].count(
            f"deployment notes: {dn.ENV_FILE} is not set: no storage warning or restart hint "
            "rides these replies (not a hosted deployment)") == 1
        caplog.clear()
        monkeypatch.setenv(dn.ENV_FILE, str(tmp_path / "missing.json"))
        assert dn.notes() is None and dn.notes() is None
        st = dn.state()
        assert st["file_set"] is True and st["failed"] == 2 and "FileNotFoundError" in st["last_error"]
        assert len(caplog.records) == 1 and "could not be read" in caplog.records[0].getMessage()
        good = tmp_path / "n.json"
        good.write_text(json.dumps({"warnings": []}))
        monkeypatch.setenv(dn.ENV_FILE, str(good))
        assert dn.notes() == {"warnings": []} and dn.state()["read"] == 1


# -- the save's state: age and unsaved bytes, live --

def _save(**kw):
    base = {"state": "saving", "last_good_at": time.time(), "dirty_since": None,
            "overdue_after_s": 60, "unsaved_files": 0, "unsaved_bytes": 0, "reason": None}
    return dict(base, **kw)


def test_a_healthy_save_adds_nothing(notes_file):
    _write(notes_file, warnings=[], save=_save())
    assert "storage_warning" not in dn.annotate("status", {"ok": True, "stage": "done"})


def test_a_save_behind_leads_the_warning_with_its_live_age(notes_file):
    now = time.time()
    _write(notes_file, warnings=["the saved essentials are 900 MB, 88% of the 1024 MB cap"],
           save=_save(state="behind", last_good_at=now - 400, dirty_since=now - 380,
                      unsaved_files=3, unsaved_bytes=5 << 20, reason="commit failed: Volume busy"))
    w = dn.annotate("status", {"ok": True, "stage": "done"})["storage_warning"]
    assert w.startswith("Saving is behind")             # first: an outline cuts the tail
    assert "6 min" in w and "3 files" in w and "5 MB" in w and "Volume busy" in w
    assert "88%" in w


def test_a_writer_that_stopped_still_reads_as_overdue(notes_file):
    """The age is the reader's clock, not the writer's: a loop that hangs
    after it marked a change leaves notes that say "saving" forever."""
    now = time.time()
    _write(notes_file, save=_save(last_good_at=now - 900, dirty_since=now - 600))
    w = dn.annotate("status", {"ok": True, "stage": "done"})["storage_warning"]
    assert w.startswith("Saving is behind") and "overdue" in w and "15 min" in w


def test_a_frozen_save_is_said_once(notes_file):
    reason = "the essentials are 21 GB, over the hard maximum of 20480 MB: saving is stopped"
    _write(notes_file, warnings=[reason],
           save=_save(state="frozen", last_good_at=time.time() - 7200, unsaved_files=1,
                      unsaved_bytes=100, reason=reason))
    w = dn.annotate("status", {"ok": True, "stage": "done"})["storage_warning"]
    assert w.startswith("Saving is frozen") and w.count("hard maximum") == 1 and "2 h" in w


def test_a_malformed_save_block_never_costs_a_reply(notes_file):
    p = {"ok": True, "stage": "done"}
    for bad in ('{"save": 1}', '{"save": {"state": "behind", "last_good_at": "x"}}',
                '{"save": {"state": [], "unsaved_files": "many"}}'):
        notes_file.write_text(bad)
        got = dn.annotate("status", p)
        assert got == p or got["storage_warning"].startswith("Saving is"), bad


def test_float_byte_counts_do_not_drop_the_other_notes(notes_file):
    """A float unsaved_bytes raised in the line and took the
    storage warning down with it."""
    _write(notes_file, warnings=["over the cap"],
           save=_save(state="behind", last_good_at=time.time() - 100, unsaved_files=1,
                      unsaved_bytes=1048576.0))
    w = dn.annotate("status", {"ok": True, "stage": "done"})["storage_warning"]
    assert "1 MB" in w and "over the cap" in w


# -- the page's own warnings (webui/savenotice.js): the save, where one that a newer edit overtook has a minute, and a
#    restart without a final save --

NOW = 1_800_000_000.0


@pytest.mark.parametrize("save, trouble", [
    (dict(last_good_at=NOW - 5), None),                                         # nothing unsaved
    (dict(dirty_since=NOW - 30), None),                                         # an edit that waits for its save
    (dict(state="off"), {"off": True}),                                         # the owner's own choice: no warning
    # a save that failed counts at once, also from a writer that doesn't say whether an edit overtook it
    (dict(state="behind", last_good_at=NOW - 9, dirty_since=NOW - 3, reason="Volume busy"),
     {"last_good_s": 9, "reason": "Volume busy"}),
    (dict(state="behind", last_good_at=NOW - 9, dirty_since=NOW - 3, reason="Volume busy", overtaken=False),
     {"last_good_s": 9, "reason": "Volume busy"}),
    # one that a newer edit overtook retries within seconds, so it counts after a minute
    (dict(state="behind", dirty_since=NOW - 60, reason="1 file changed", overtaken=True), None),
    (dict(state="behind", last_good_at=NOW - 400, dirty_since=NOW - 61, reason="1 file changed", overtaken=True),
     {"last_good_s": 400, "reason": "1 file changed"}),
    (dict(state="frozen", last_good_at=NOW - 7.9, reason="over the hard maximum"),
     {"last_good_s": 7, "reason": "over the hard maximum"}),
    (dict(state="frozen", last_good_at=None), {"last_good_s": None, "reason": None}),
    (dict(dirty_since=NOW - 30, overdue_after_s=10), None),                     # late, but no save has failed
    # a writer that stopped after it marked a change says "saving" forever
    (dict(last_good_at=NOW - 900, dirty_since=NOW - 600),
     {"last_good_s": 900, "reason": "a change from 10 min ago is overdue for a save"}),
])
def test_the_page_is_warned_at_once_of_a_failed_save_and_after_a_minute_of_a_late_one(save, trouble):
    assert dn.save_trouble({"save": _save(**save)}, now=NOW) == trouble


DAY = 86400.0


@pytest.mark.parametrize("restart, told", [
    (dict(at=NOW - 60, clean=False, restored_save_at=NOW - 90), {"at": NOW - 60, "saved_at": NOW - 90}),
    (dict(at=NOW - 3 * DAY, clean=False), {"at": NOW - 3 * DAY, "saved_at": None}),
    (dict(at=NOW - 3 * DAY - 1, clean=False, restored_save_at=NOW - 4 * DAY), None),             # too long ago
    (dict(at=NOW - 60, clean=True, last_unclean={"at": NOW - DAY, "restored_save_at": NOW - DAY - 9}),
     {"at": NOW - DAY, "saved_at": NOW - DAY - 9}),                                 # a clean restart came after it
    (dict(at=NOW - 60, clean=True, last_unclean={"at": NOW - 4 * DAY}), None),
    (dict(at=NOW - 60, clean=True, last_unclean="noon"), None),
    # the last container saved everything, or nobody knows, as in a file from before these keys
    (dict(at=NOW - 60, clean=True, restored_save_at=NOW - 90), None),
    (dict(at=NOW - 60, clean=None, restored_save_at=NOW - 90), None),
    (dict(at=NOW - 60, saved_copy_newest=NOW - 90, restored_files=3), None),
    # no usable time of the restored save, so the page names none
    (dict(at=NOW - 60, clean=False, restored_save_at="noon"), {"at": NOW - 60, "saved_at": None}),
    (dict(at=NOW - 60, clean=False, restored_save_at=float("nan")), {"at": NOW - 60, "saved_at": None}),
    # a damaged block
    (dict(at=float("nan"), clean=False), None),
    (dict(at="noon", clean=False), None),
    (dict(clean=False), None),
    ([], None),
    (None, None),
])
def test_the_page_is_told_for_three_days_of_a_restart_without_a_final_save(restart, told):
    assert dn.unsaved_restart({"restart": restart}, now=NOW) == told


def _poll(actor="human:local"):
    """The reply of GET /api/activity to a page of ``actor``."""
    replies = []

    class Page(ApiRoutesMixin):
        server = SimpleNamespace(activity=activity.Feed(), workdir=None)

        def _query(self):
            return {}

        def _request_actor(self):
            return actor

        def _send_json(self, code, reply):
            replies.append((code, reply))
    Page()._activity_get()
    (code, reply), = replies
    assert code == 200, reply
    return reply


def test_the_pages_poll_carries_the_warnings(notes_file):
    saved, left = _save(last_good_at=time.time() - 120), "The saved copy leaves out 2 of 9 stored sweeps (3.0 MiB)."
    plain = set(_poll())
    for text in ("{not json", "[]", '{"save": 1, "restart": 1}'):
        notes_file.write_text(text)
        assert set(_poll()) == plain, text
    at = time.time() - 60
    _write(notes_file, save=saved, warnings=[left], restart={"at": at, "clean": False, "restored_save_at": at - 30})
    told = _poll()
    assert set(told) - plain == {"saves", "unsaved_restart", "storage_warning"}
    assert told["unsaved_restart"] == {"at": at, "saved_at": at - 30} and told["storage_warning"] == left
    _write(notes_file, save=dict(saved, state="off"))
    assert _poll()["save_trouble"] == {"off": True}, "the page must not say that saving works again"
    _write(notes_file, save=dict(saved, state="frozen", reason="over the hard maximum"), warnings=[left])
    told = _poll()
    assert told["save_trouble"]["reason"] == "over the hard maximum" and told["save_trouble"]["last_good_s"] >= 120
    assert "saves" not in told and "storage_warning" not in told
    # nobody's page stops asking after this reply, so it could never take the warning down
    nobody = _poll("human:public")
    assert nobody["for_you"] is False and "save_trouble" not in nobody
