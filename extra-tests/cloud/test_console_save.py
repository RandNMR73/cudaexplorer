import json
import subprocess

import persist
from test_console_memory import HARNESS, _console_dom, _script, needs_node

PROBE = r"""
(() => {
  const rows = () => { const k = $("dl").kids, o = {}; for (let i = 0; i < k.length; i += 2) o[k[i].textContent] = k[i + 1].textContent; return o; };
  show(STATUS, {});
  process.stdout.write(JSON.stringify({row: rows()["Saving"], banner: $("savewarn").textContent,
                                       hidden: $("savewarn").hidden}));
})();
"""


def _show(save):
    status = {"settings": {"warm_minutes": 30}, "volume": {"save": save} if save is not None else {}}
    js = (f"const STATUS = {json.dumps(status)}, REPLY = STATUS;\n" + HARNESS + _script() + PROBE)
    r = subprocess.run(["node", "-e", js], capture_output=True, text=True, timeout=30)
    assert r.returncode == 0, r.stderr[-3000:]
    return json.loads(r.stdout)


@needs_node
def test_a_save_behind_shows_a_banner_and_the_row_names_the_failures():
    got = _show({"state": "behind", "last_good_age_s": 312.4, "unsaved_files": 3,
                 "unsaved_bytes": 5 << 20, "counts": {"commit_failures": 2},
                 "line": "Saving is behind: the last good save was 5 min ago; retrying"})
    assert not got["hidden"] and got["banner"].startswith("Saving is behind")
    assert got["row"] == ("behind; last good save 312 s ago; 3 files (5.0 MiB) not saved yet; "
                          "since the start: 2 failed commits")


@needs_node
def test_a_healthy_save_has_no_banner():
    got = _show({"state": "saving", "last_good_age_s": 3, "unsaved_files": 0, "counts": {}, "line": None})
    assert got["hidden"] and got["row"] == "saving; last good save 3 s ago"


@needs_node
def test_an_older_studio_without_the_save_block():
    got = _show(None)
    assert got["hidden"] and "older" in got["row"]


PROBE_ROWS = r"""
(() => {
  const rows = () => { const k = $("dl").kids, o = {}; for (let i = 0; i < k.length; i += 2) o[k[i].textContent] = k[i + 1].textContent; return o; };
  show(STATUS, {});
  const r = rows();
  process.stdout.write(JSON.stringify({hold: r["Hold"], restart: r["Last restart"], saving: r["Saving"],
                                       last: r["Last save"], copy: r["Saved copy"], banner: $("savewarn").textContent}));
})();
"""


def _rows(extra):
    status = {"settings": {"warm_minutes": 30}, "volume": {}, **extra}
    js = (f"const STATUS = {json.dumps(status)}, REPLY = STATUS;\n" + HARNESS + _script() + PROBE_ROWS)
    r = subprocess.run(["node", "-e", js], capture_output=True, text=True, timeout=30)
    assert r.returncode == 0, r.stderr[-3000:]
    return json.loads(r.stdout)


@needs_node
def test_the_console_says_the_hold_the_last_restart_and_a_stalled_save():
    got = _rows({"hold": {"held": True, "why": "1 CUDA Explorer job running",
                          "jobs": {"in_flight": 1}},
                 "restart": {"clean": False, "restored_age_s": 1010.2,
                             "cause": "the previous container stopped without its final save"},
                 "volume": {"save": {"state": "stalled", "last_good_age_s": 960, "counts": {},
                                     "line": "Saving is stalled: the last good save was 16 min ago"}}})
    assert got["hold"] == "one container held: 1 CUDA Explorer job running"
    assert got["restart"] == ("NOT clean: the previous container stopped without its final save; "
                              "the restored copy was 1010 s old")
    assert got["saving"].startswith("stalled; last good save 960 s ago")
    assert got["banner"].startswith("Saving is stalled")
    got = _rows({})
    assert "older" in got["hold"] and "older" in got["restart"]


@needs_node
def test_the_last_save_is_the_last_one_that_worked():
    failed = {"at": 1.7e9 + 3600, "failed": 1, "commit_error": "busy", "evicted": 2}
    good, never = (_rows({"volume": {"last_sync": failed, "save": {"state": "behind", "counts": {}, "last_good_at": at}}})["last"]
                   for at in (1.7e9, None))
    assert good.endswith("(2 old history files left out)") and "undefined" not in good and never == "not yet"
    later = _rows({"volume": {"last_sync": failed, "save": {"state": "saving", "counts": {}, "last_good_at": 1.7e9 + 3600}}})["last"]
    assert later != good


@needs_node
def test_the_saved_copys_row_says_what_the_copy_leaves_out():
    volume = {"used_bytes": 300 << 20, "cap_bytes": 4096 << 20, "last_sync": {}}
    assert _rows({"volume": volume})["copy"] == "300.0 MiB of 4096.0 MiB"
    left = "The saved copy leaves out 3 of 200 stored sweeps (2.5 MiB)."
    assert _rows({"volume": {**volume, "warning": left}})["copy"] == "300.0 MiB of 4096.0 MiB — " + left
    refused = {**volume, "warning": "Too much.", "last_sync": {"refused": "Too much."}}      # said once
    assert _rows({"volume": refused})["copy"] == "300.0 MiB of 4096.0 MiB — Too much."


def test_the_caps_hint_names_the_sweeps_limit_that_a_save_applies():
    assert f"the newest are kept, up to {persist.SWEEPS_CAP_MB} MiB within the cap" in _console_dom()["hints"]["pcap"]


@needs_node
def test_named_workspace_refusal_is_reported_without_restart_retries():
    for code in ("personal_processes_alive", None):
        probe = r"""
(async () => {
  let attempts = 0, waits = 0;
  globalThis.setTimeout = fn => { waits++; fn(); };
  globalThis.fetch = async () => {
    attempts++;
    const failed = attempts === 1;
    return {status: failed ? 503 : 200, ok: !failed,
      text: async () => JSON.stringify(failed ?
        {code: REFUSAL, error: "Workspace cleanup is still pending."} : {ok: true})};
  };
  let error = null, result = null;
  try { result = await call({ws: "workspace", app: "studio", tok: "token"}, "/_kg/api/workspaces"); }
  catch (e) { error = {status: e.status, message: e.message}; }
  process.stdout.write(JSON.stringify({attempts, waits, error, result}));
})().catch(e => { process.stderr.write(String(e.stack)); process.exit(1); });
"""
        js = f"const REPLY = {{}}, REFUSAL = {json.dumps(code)};\n" + HARNESS + _script() + probe
        run = subprocess.run(["node", "-e", js], capture_output=True, text=True, timeout=30)
        assert run.returncode == 0, run.stderr[-3000:]
        got = json.loads(run.stdout)
        if code:
            assert got == {"attempts": 1, "waits": 0,
                           "error": {"status": 503, "message": "Workspace cleanup is still pending."},
                           "result": None}
        else:
            assert got == {"attempts": 2, "waits": 1, "error": None, "result": {"ok": True}}


# "When you are done" (console.html release): each call the page sends, and what it then shows. ANSWERS maps the
# last part of a call's path to its answer, or to a number, the status of a refusal. With SWITCHES the owner changes
# Capacity under Settings and saves instead.
PROBE_STOP = r"""
(async () => {
  const sent = [];
  globalThis.fetch = async (url, opts) => {
    const name = url.split("/").pop(), got = ANSWERS[name];
    sent.push([name, opts.body ? JSON.parse(opts.body) : null]);
    const status = typeof got === "number" ? got : 200;
    return {status, ok: status === 200, text: async () => JSON.stringify(status === 200 ? got : {error: "no such call"})};
  };
  let asked = 0;
  window.confirm = () => { asked++; return CONFIRMS; };
  $("ws").value = "ws"; $("app").value = "app"; $("tok").value = "t".repeat(30);
  $("b-rel-discard").hidden = true;                // as the page's own markup has it
  const now = () => ({sent: sent.splice(0), asked, said: $("m-release").textContent,
                      discard: !$("b-rel-discard").hidden});
  const out = {};
  if (ANSWERS.status) { show(ANSWERS.status, {}); out.shown = now(); }
  if (SWITCHES) {
    $("np").value = "false"; await saveSettings();
    return process.stdout.write(JSON.stringify({...now(), said: $("m-save").textContent}));
  }
  await release("studio"); out.stop = now();
  if (!$("b-rel-discard").hidden) { await $("b-rel-discard").onclick(); out.discard = now(); }
  process.stdout.write(JSON.stringify(out));
})().catch(e => { process.stderr.write(String(e.stack)); process.exit(1); });
"""

LINE = "3 files (12 KB) are not saved: the Volume commit failed: Volume busy"
UNSAVED = {"state": "unsaved", "files": 3, "bytes": 12288, "line": LINE}


def _stop(answers, confirms=True, switches=False):
    js = (f"const ANSWERS = {json.dumps(answers)}, CONFIRMS = {json.dumps(confirms)}, REPLY = {{}}, "
          f"SWITCHES = {json.dumps(switches)};\n" + HARNESS + _script() + PROBE_STOP)
    r = subprocess.run(["node", "-e", js], capture_output=True, text=True, timeout=30)
    assert r.returncode == 0, r.stderr[-3000:]
    return json.loads(r.stdout)


LEFT_OUT = {"state": "saved", "warning": "The saved copy leaves out 1 large file(s).",
            "line": "everything that the saved copy has room for is saved. The saved copy leaves out 1 large file(s)."}
OFF = {"state": "off", "line": "saving is off, so changes since the last saved copy are not kept"}


@needs_node
def test_a_switch_saves_first_and_names_what_it_loses():
    """It ends the container like a stop, and the owner only changed a setting."""
    status = {"settings": {"warm_minutes": 30, "nonpreemptible": True, "persist_mode": "essentials",
                           "persist_cap_mb": 4096}, "settings_rev": 7, "volume": {}}

    def switch(save, confirms=True):
        answers = {"status": status, "settings": status, "save": save if save == 404 else {"save": save}}
        got = _stop(answers, confirms, switches=True)
        settings = [body for name, body in got["sent"] if name == "settings"]
        assert got["sent"][0] == ["save", {}] and len(settings) == (1 if confirms else 0)
        assert got["said"] == ("Saved." if confirms else "Not switched.")
        return got["asked"], settings and settings[0].get("discard_unsaved")
    assert switch({"state": "saved", "line": "everything is saved"}) == (0, None)
    assert switch(LEFT_OUT) == (1, None), "the studio still saves first"
    assert switch(404) == (1, None), "an older studio refuses the unknown field"
    assert switch(OFF) == switch(UNSAVED) == (1, True)
    for save in (LEFT_OUT, OFF, UNSAVED, 404):
        assert switch(save, confirms=False) == (1, [])


@needs_node
def test_only_a_studio_that_looks_again_is_said_to_stay_up():
    answers = {"save": {"save": {"state": "saved", "line": "everything is saved"}}, "release": {"release": {}}}
    assert "If that fails it stays up" in _stop(answers)["stop"]["said"]
    said = _stop({**answers, "save": 404})["stop"]["said"]
    assert "stays up" not in said and "An older studio doesn't look again" in said


@needs_node
def test_a_stop_saves_first_and_then_asks_for_the_release():
    got = _stop({"save": {"save": {"state": "saved", "line": "everything is saved"}}, "release": {"release": {}}})
    assert got["stop"]["sent"] == [["save", {}], ["release", {"what": "studio"}]]
    assert got["stop"]["said"].startswith("Stopping this studio.") and not got["stop"]["discard"]


@needs_node
def test_a_stop_that_loses_something_is_confirmed_first():
    for save in (OFF, LEFT_OUT):
        answers = {"save": {"save": save}, "release": {"release": {}}}
        got = _stop(answers)["stop"]
        assert got["asked"] == 1 and [name for name, _ in got["sent"]] == ["save", "release"]
        got = _stop(answers, confirms=False)["stop"]
        assert [name for name, _ in got["sent"]] == ["save"] and got["said"] == "Not stopped."


@needs_node
def test_a_stop_with_unsaved_work_is_not_sent_and_only_a_confirmed_discard_is():
    answers = {"save": {"save": UNSAVED}, "release": {"release": {}}}
    got = _stop(answers)
    assert got["stop"]["sent"] == [["save", {}]], "the studio was not asked to stop"
    assert got["stop"]["said"].startswith("Not stopped: " + LINE) and got["stop"]["discard"]
    assert got["discard"]["asked"] == 1
    assert got["discard"]["sent"] == [["release", {"what": "studio", "discard_unsaved": True}]]
    assert _stop(answers, confirms=False)["discard"]["sent"] == []


@needs_node
def test_an_older_studio_is_stopped_only_after_a_warning():
    answers = {"save": 404, "release": {"release": {}}}
    got = _stop(answers)["stop"]
    assert got["asked"] == 1 and [name for name, _ in got["sent"]] == ["save", "release"]
    got = _stop(answers, confirms=False)["stop"]
    assert [name for name, _ in got["sent"]] == ["save"] and got["said"] == "Not stopped."


@needs_node
def test_the_console_shows_a_stop_that_the_studio_refused_later():
    def shown(save):
        status = {"settings": {"warm_minutes": 30}, "volume": {"save": save},
                  "release": {"what": "studio", "done": True, "unsaved": UNSAVED}}
        return _stop({"status": status, "save": {"save": UNSAVED}})["shown"]
    got = shown({"state": "behind", "dirty_since": 5})
    assert got["said"].startswith("Not stopped: " + LINE) and got["discard"]
    got = shown({"state": "saving", "dirty_since": None})
    assert "Everything is saved now" in got["said"] and not got["discard"]


PROBE_CONNECT = r"""
(async () => {
  const asked = [];
  globalThis.fetch = async url => {
    const np = new URL(url).hostname.includes("-np"), status = url.endsWith("/status");
    if (status) asked.push(np);
    return {status: status ? 200 : 404, ok: status, text: async () => JSON.stringify(status ? (np ? ACTIVE : PASSIVE) : {})};
  };
  $("ws").value = "ws"; $("app").value = "app"; $("tok").value = "t".repeat(30);
  $("b-rel-discard").hidden = true;
  await connect();
  process.stdout.write(JSON.stringify({asked, said: $("m-release").textContent, discard: !$("b-rel-discard").hidden}));
})().catch(e => { process.stderr.write(String(e.stack)); process.exit(1); });
"""


@needs_node
def test_connect_shows_the_status_of_the_web_function_that_holds_the_work():
    """The passive one answers first for a non-preemptible studio, and knows nothing of a refused stop."""
    settings = {"warm_minutes": 30, "nonpreemptible": True}
    passive = {"settings": settings, "passive": True, "volume": {"save": {"state": "saving", "dirty_since": None}}}
    active = {"settings": settings, "volume": {"save": {"state": "behind", "dirty_since": 5}},
              "release": {"what": "studio", "done": True, "unsaved": UNSAVED}}
    js = (f"const PASSIVE = {json.dumps(passive)}, ACTIVE = {json.dumps(active)}, REPLY = {{}};\n"
          + HARNESS + _script() + PROBE_CONNECT)
    r = subprocess.run(["node", "-e", js], capture_output=True, text=True, timeout=30)
    assert r.returncode == 0, r.stderr[-3000:]
    got = json.loads(r.stdout)
    assert got["asked"] == [False, True] and got["discard"] and got["said"].startswith("Not stopped: " + LINE)
