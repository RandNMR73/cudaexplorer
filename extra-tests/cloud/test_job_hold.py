import http.server
import json
import threading
import time
from types import SimpleNamespace

from test_lease import FakeDict
from wait import wait_until

import pytest

modal = pytest.importorskip("modal")

LANES = {"max_parallel_ops": 4, "max_workers": 4,
         "active": [{"lane": "gemm", "worker": True},
                    {"lane": "llama", "worker": True, "op": "ktime", "name": "llama",
                     "actor": "agent:a", "elapsed_ms": 241000, "state": "running"}],
         "pending": [{"op": "ktime", "name": "llama", "actor": "agent:a", "lane": "llama",
                      "stage": "running", "elapsed_ms": 241500, "stage_ms": 240000},
                     {"op": "sassrun", "name": "gemm2", "actor": "agent:a", "lane": None,
                      "stage": "the server has the request", "elapsed_ms": 900, "stage_ms": 900}]}


class _Status(http.server.BaseHTTPRequestHandler):
    body = {"ok": True, "lanes": LANES}
    lanes_route = None                     # None: 404; else the /api/lanes body
    seen = []

    def do_GET(self):
        type(self).seen.append(self.path)
        if self.path == "/api/lanes":
            if type(self).lanes_route is None:
                self.send_response(404)
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            data = json.dumps(type(self).lanes_route).encode()
        else:
            data = json.dumps(type(self).body).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *a):
        pass


@pytest.fixture()
def status_server():
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Status)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    _Status.seen, _Status.lanes_route = [], None
    _Status.body = {"ok": True, "lanes": LANES}
    yield f"http://127.0.0.1:{srv.server_address[1]}"
    srv.shutdown()
    srv.server_close()


class _Fn:
    def __init__(self, log, name):
        self.log, self.name = log, name

    def __call__(self):
        return self

    def update_autoscaler(self, **kw):
        self.log.append((self.name, kw))


@pytest.fixture()
def dep(tmp_path, monkeypatch):
    monkeypatch.setattr(modal, "is_local", lambda: False)   # no image build
    monkeypatch.setenv("KG_STUDIO_TOKENS_JSON", json.dumps({"owner": "o" * 32, "agents": {}}))
    import app
    monkeypatch.setattr(app, "STATE", str(tmp_path / "state"))
    monkeypatch.setattr(app, "VOL", str(tmp_path / "vol"))
    monkeypatch.setattr(app, "NOTES_FILE", str(tmp_path / "notes.json"))
    monkeypatch.setattr(app, "state", FakeDict())
    monkeypatch.setattr(app, "GUARD_SCHEDULED", False)
    monkeypatch.setattr(app, "apply_kbox_router", lambda s: {"managed": False, "why": "test"})
    monkeypatch.setattr(app, "restore_gpu_windows", lambda: [])
    monkeypatch.setattr(app, "took_tutorials", lambda state: True)     # only such a workspace is offered new ones
    log = []
    monkeypatch.setattr(app.modal.Cls, "from_name", lambda a, c: _Fn(log, c))
    app.state.put("settings:1", dict(app.DEFAULTS, warm_minutes=5))
    app.state.put("settings_n", 1)
    d = app.Deployment("Web", False)
    d.refresh_settings()
    d.procs["kscope"] = object()           # the serve is up (only then is it asked)
    monkeypatch.setattr(d, "LOOP_POLL_S", 0.02)
    monkeypatch.setattr(d, "RELEASE_POLL_S", 0.01)
    monkeypatch.setattr(d, "STOP_AFTER_ANSWER_S", 0.0)
    # This studio has no lease, so it can't save, and unsaved work would hold it. test_settings_app.py stops
    # one that really saves.
    monkeypatch.setattr(d, "_save_tick", lambda now: None)
    monkeypatch.setattr(d, "save_now", lambda: {"state": "saved", "line": "everything is saved"})
    jobs = {"rows": []}
    monkeypatch.setattr(app, "kscope_jobs", lambda *a, **k: list(jobs["rows"]), raising=False)
    return app, d, log, jobs


def _web(log):
    return [kw for name, kw in log if name == "Web"]


@pytest.fixture()
def app_mod(monkeypatch):
    monkeypatch.setattr(modal, "is_local", lambda: False)
    monkeypatch.setenv("KG_STUDIO_TOKENS_JSON", json.dumps({"owner": "o" * 32, "agents": {}}))
    import app
    return app


def test_the_serves_pending_requests_and_busy_lanes_are_its_jobs(app_mod, status_server):
    app = app_mod
    app._NO_LANES_ROUTE.clear()
    rows = app.kscope_jobs(status_server)              # a serve with no /api/lanes: its status
    assert sorted((r["op"], r["name"]) for r in rows) == [("ktime", "llama"), ("sassrun", "gemm2")]
    _Status.body = {"ok": True, "lanes": dict(LANES, pending=[])}
    try:
        assert [r["name"] for r in app.kscope_jobs(status_server)] == ["llama"]
        _Status.body = {"ok": True}
        with pytest.raises(ValueError, match="lanes"):
            app.kscope_jobs(status_server)
    finally:
        _Status.body = {"ok": True, "lanes": LANES}


@pytest.mark.parametrize("case", ["ends", "modal is down", "lease lost"])
def test_a_start_that_fails_ends_the_hold_that_a_killed_container_left(dep, monkeypatch, case):
    app, d, log, _jobs = dep
    for step in ("watch_kbox_url_if_pending", "_ensure_viewer", "read_settings", "restore_clocks", "acquire_lease",
                 "start_heartbeat"):
        monkeypatch.setattr(d, step, lambda: None)

    def damaged():
        raise OSError("the saved copy can't be read")
    monkeypatch.setattr(d, "restore", damaged)
    d.lease = SimpleNamespace(lost=lambda: case == "lease lost")      # then the hold is the next container's
    if case == "modal is down":
        def down(a, c):
            raise ConnectionError("Modal does not answer")
        monkeypatch.setattr(app.modal.Cls, "from_name", down)
    log.clear()
    with pytest.raises(OSError, match="the saved copy can't be read"):
        d.start()
    assert log == ([("Web", {"min_containers": 0})] if case == "ends" else []), \
        "Modal keeps no container, and the idle window stays as the owner set it"


def test_a_job_past_the_requests_window_holds_one_container_without_the_guard(dep):
    app, d, log, jobs = dep
    window = 5 * 60
    now = time.time()
    d.last_request = d.last_activity = now - window + 30      # Modal stops it in 30 s
    d._request_seq += 1
    jobs["rows"] = [{"op": "ktime", "name": "llama"}]
    d.poll_jobs(now)
    assert d.jobs["running"] == 1 and d.activity_at(now) >= now, "a running job is activity"
    assert d.last_activity < now, "... kept apart from the requests'"
    out = d.apply_to_modal(idle_s=0.0)
    assert out["held"] and "job" in out["why"]
    assert _web(log)[-1] == {"scaledown_window": window, "min_containers": 1}
    assert d.status()["hold"]["held"] is True


def test_no_hold_while_the_requests_own_window_keeps_it(dep):
    app, d, log, jobs = dep
    now = time.time()
    d.last_request = now - 10
    d.jobs = {"running": 1, "rows": [], "read_at": now, "error": None, "error_since": None}
    d._job_seen_at = now
    assert d.job_hold(now) is None


def test_the_hold_lasts_warm_minutes_after_the_job_then_goes(dep):
    app, d, log, jobs = dep
    t = time.time()
    d.last_request = t - 3600
    d.jobs = {"running": 0, "rows": [], "read_at": t, "error": None, "error_since": None}
    d._job_seen_at = t                                   # the job was last seen running now
    assert "after a job" in d.job_hold(t + 60)
    assert "after a job" in d.job_hold(t + 5 * 60 - 1)
    assert d.job_hold(t + 5 * 60 + 1) is None
    d.last_request = t + 30                              # a request after the job: Modal's window
    assert d.job_hold(t + 60) is None


def test_an_unreadable_status_keeps_a_hold_for_a_bounded_time_and_says_so(dep):
    app, d, log, jobs = dep
    t = time.time()
    d.last_request = t - 3600
    d._job_seen_at = t
    d.jobs = {"running": 2, "rows": [], "read_at": t, "error": "URLError: refused",
              "error_since": t + 5}
    grace = d.JOB_STATUS_GRACE_S
    why = d.job_hold(t + grace - 1)
    assert why and "could not be read" in why and "URLError" in why
    assert "could not be read" not in (d.job_hold(t + grace + 1) or "")
    assert d.job_hold(t + max(grace, 5 * 60) + 1) is None
    d._job_seen_at = 0.0
    d.jobs = {"running": 0, "rows": [], "read_at": None, "error": "URLError: refused",
              "error_since": t}
    assert d.job_hold(t + 1) is None


def test_a_job_hold_has_a_ceiling(dep):
    app, d, log, jobs = dep
    t = time.time()
    d.last_request = t - d.JOB_HOLD_MAX_S - 1
    d.jobs = {"running": 1, "rows": [], "read_at": t, "error": None, "error_since": None}
    d._job_seen_at = t
    assert d.job_hold(t) is None
    assert "ceiling" in d.status()["hold"]["note"]


def test_an_idle_studio_does_not_ask_kernelscope(dep):
    app, d, log, jobs = dep
    calls = []
    real = app.kscope_jobs
    app.kscope_jobs = lambda *a, **k: calls.append(1) or real()
    try:
        t = time.time()
        d.poll_jobs(t)
        assert calls == [], "no request since the start and nothing running"
        d._request_seq += 1
        d.poll_jobs(t + 1)
        d.poll_jobs(t + 1 + d.JOB_POLL_S + 1)
        assert calls == [1], "one read for one request"
        jobs["rows"] = [{"op": "ktime"}]
        d._request_seq += 1
        d.poll_jobs(t + 30)
        d.poll_jobs(t + 30 + d.JOB_POLL_S + 1)            # running: read until it ends
        jobs["rows"] = []
        d.poll_jobs(t + 30 + 2 * d.JOB_POLL_S + 2)
        d.poll_jobs(t + 30 + 3 * d.JOB_POLL_S + 3)        # ended: no more reads
        assert len(calls) == 4
    finally:
        app.kscope_jobs = real


def test_the_loop_sets_the_hold_and_takes_it_away(dep, monkeypatch):
    app, d, log, jobs = dep
    monkeypatch.setattr(d, "JOB_POLL_S", 0.2)
    monkeypatch.setattr(d, "APPLY_RETRY_S", 0.2)
    d._applied_rev = d.settings_rev
    d._settings_at = time.time() + 60                       # no refresh in this window
    d.last_request = d.last_activity = time.time() - 5 * 60 + 20
    d._request_seq += 1
    jobs["rows"] = [{"op": "ktime", "name": "llama"}]
    t = threading.Thread(target=d.loop, daemon=True)
    t.start()
    try:
        wait_until(lambda: any(kw.get("min_containers") == 1 for kw in _web(log)), timeout_s=10,
                   msg=lambda: repr(_web(log)))
        assert _web(log)[-1]["min_containers"] == 1
        jobs["rows"] = []
        wait_until(lambda: not d.jobs["running"], timeout_s=10)
        assert d.jobs["running"] == 0
        d._job_seen_at = time.time() - 3600                 # its warm time after the job ran out
        wait_until(lambda: _web(log)[-1]["min_containers"] == 0, timeout_s=10, msg=lambda: repr(_web(log)))
        assert _web(log)[-1]["min_containers"] == 0
    finally:
        d.stop.set()
        t.join(5)


def test_a_hold_that_modal_took_only_in_part_is_applied_again(dep, monkeypatch):
    """The active function's minimum was set and the other one's call failed. Nothing else would drop it later."""
    app, d, log, _jobs = dep
    fails = [1]

    def web(_app, name):
        fn = _Fn(log, name)
        if name == "WebNP" and fails:
            raise ConnectionError("Modal is not reachable")
        return fn
    monkeypatch.setattr(app.modal.Cls, "from_name", web)
    monkeypatch.setattr(d, "hold_reason", lambda now: "unsaved work")
    with pytest.raises(ConnectionError):
        d.apply_to_modal(idle_s=0.0)
    assert _web(log)[-1]["min_containers"] == 1
    monkeypatch.setattr(d, "hold_reason", lambda now: None)
    assert d.hold["held"] is None and d.hold_wanted(time.time(), 0.0) != d.hold["held"], "so the loop applies it"
    fails.clear()
    d.apply_to_modal(idle_s=0.0)
    assert _web(log)[-1]["min_containers"] == 0 and d.hold["held"] is False


def test_the_stop_is_asked_again_until_modal_accepts_it(dep, monkeypatch):
    """A studio that is retiring takes no regular work, so one refused call must not leave it running."""
    app, _d, _log, _jobs = dep
    import modal.experimental
    asked = []

    def stop():
        asked.append(1)
        if len(asked) < 3:
            raise ConnectionError("Modal is not reachable")
    monkeypatch.setattr(modal.experimental, "stop_fetching_inputs", stop)
    monkeypatch.setattr(app, "STOP_RETRY_S", 0.01)
    app._stop_taking_requests()
    wait_until(lambda: len(asked) == 3, timeout_s=10, msg=lambda: repr(asked))


def test_a_studio_release_waits_for_running_jobs_then_stops(dep, monkeypatch):
    app, d, log, jobs = dep
    stopped = []
    monkeypatch.setattr(app, "_stop_taking_requests", lambda: stopped.append(time.time()))
    monkeypatch.setattr(d, "JOB_POLL_S", 0.02)
    d.jobs = {"running": 1, "rows": [{"op": "ktime", "name": "llama"}], "read_at": time.time(),
              "error": None, "error_since": None}
    jobs["rows"] = [{"op": "ktime", "name": "llama"}]
    d.release({"what": "studio"})
    wait_until(lambda: bool(d.release_state and d.release_state.get("results")), msg=lambda: repr(d.release_state))
    st = d.release_state
    assert not st["done"] and not stopped and not d.retiring
    assert "waiting" in st["results"][-1]["result"] and "1 job" in st["results"][-1]["result"]
    jobs["rows"] = []
    d._request_seq += 1
    t = threading.Thread(target=d.loop, daemon=True)        # the loop reads the serve
    t.start()
    try:
        wait_until(lambda: bool(stopped), timeout_s=10)
        assert stopped and d.retiring and d.release_state["done"]
        assert "after" in d.release_state["results"][-1]["result"]
        assert _web(log)[-1] == {"min_containers": 0}
        assert d.apply_to_modal(idle_s=0.0).get("deferred"), "no hold goes back after a release"
    finally:
        d.stop.set()
        t.join(5)


@pytest.mark.parametrize("shape", ["block", "wrapped"])
def test_the_lanes_route_is_read_first_and_the_status_only_without_it(app_mod, status_server, shape):
    app = app_mod
    app._NO_LANES_ROUTE.clear()
    _Status.lanes_route = LANES if shape == "block" else {"ok": True, "lanes": LANES}
    rows = app.kscope_jobs(status_server)
    assert len(rows) == 2 and _Status.seen == ["/api/lanes"]
    _Status.seen, _Status.lanes_route = [], None
    other = status_server + "/"                        # (another serve: nothing remembered)
    assert len(app.kscope_jobs(other)) == 2 and _Status.seen == ["/api/lanes", "/api/status"]
    _Status.seen = []
    app.kscope_jobs(other)
    assert _Status.seen == ["/api/status"], "a 404 is remembered for that serve"


def test_job_activity_cannot_hold_past_the_ceiling_with_the_guard(dep, monkeypatch):
    app, d, log, jobs = dep
    monkeypatch.setattr(app, "GUARD_SCHEDULED", True)
    d.settings = dict(d.settings, warm_minutes=120)
    d._settings_at = time.time() + 60
    d._applied_rev = d.settings_rev
    t = time.time()
    d.last_request = d.last_activity = t - 7 * 3600            # past the 6 h ceiling
    d._request_seq += 1
    jobs["rows"] = [{"op": "ktime", "name": "stuck"}]
    th = threading.Thread(target=d.loop, daemon=True)
    th.start()
    try:
        wait_until(lambda: d.jobs["running"] == 1 and app.state.get(app.LAST_REQUEST_KEY) == d.last_request,
                   timeout_s=5)
    finally:
        d.stop.set()
        th.join(5)
    assert d.jobs["running"] == 1
    assert all(kw.get("min_containers") != 1 for kw in _web(log)), _web(log)
    flushed = app.state.get("last_activity")
    assert flushed is None or flushed <= d.last_request + d.JOB_HOLD_MAX_S + 1, \
        "the guard's idle clock never runs past the ceiling"
    assert app.state.get(app.LAST_REQUEST_KEY) == d.last_request, "the loop flushes the request"


def test_job_sightings_never_move_the_ceiling_across_restarts(dep):
    """The loop once flushed the activity clock, which counts a running job's sightings, and
    a start took its last request from it. So a job that resumed after each restart pushed the
    6 h ceiling forward every time. The request is flushed and restored as its own key."""
    app, d, _log, _jobs = dep
    t0 = time.time() - 12 * 3600
    d.last_request = d.last_activity = t0                     # the last real request
    d.flush_clocks(t0)
    for hours in (2, 4, 6, 8, 10):                            # a restart, then the job again
        now = t0 + hours * 3600
        d = app.Deployment("Web", False)
        d.refresh_settings()
        d.restore_clocks()
        assert d.last_request == t0, (hours, d.last_request - t0)
        d.jobs = {"running": 1, "rows": [{"op": "ktime", "name": "stuck"}], "read_at": now,
                  "error": None, "error_since": None}
        d._job_seen_at = now
        assert bool(d.job_hold(now)) == (hours <= 6), (hours, d.job_hold(now))
        assert d.activity_at(now) == min(now, t0 + d.JOB_HOLD_MAX_S)
        d.flush_clocks(now)
        assert app.state.get(app.LAST_REQUEST_KEY) == t0
        assert app.state.get("last_activity") == min(now, t0 + d.JOB_HOLD_MAX_S)
    d.last_request = d.last_activity = now = t0 + 11 * 3600   # a real request moves it
    d.flush_clocks(now)
    d = app.Deployment("Web", False)
    d.restore_clocks()
    assert d.last_request == now and d.last_activity == now


def test_a_failed_read_of_the_request_keeps_the_activity_clock(dep, monkeypatch):
    """One failed Dict read at a start must not give a running job a fresh ceiling, nor reset
    the guard's idle clock: the request falls back to the activity clock just read."""
    app, d, _log, _jobs = dep
    t = time.time() - 4 * 3600
    app.state.put("last_activity", t)
    app.state.put(app.LAST_REQUEST_KEY, t - 3600)
    real_get = app.state.get

    def get(k, *a):
        if k == app.LAST_REQUEST_KEY:
            raise ConnectionError("the Dict is unreachable")
        return real_get(k, *a)
    monkeypatch.setattr(app.state, "get", get)
    d.restore_clocks()
    assert d.last_activity == d.last_request == t
    d.flush_clocks(time.time())
    assert real_get(app.LAST_REQUEST_KEY) == t - 3600, "the guess is never saved as the request"
    d.last_request = d.last_activity = now = time.time()      # a real request is
    d.flush_clocks(now)
    assert real_get(app.LAST_REQUEST_KEY) == now


def test_a_start_after_a_studio_that_flushed_no_request_reads_its_activity(dep):
    """A Dict an older studio wrote holds only last_activity: the start reads it as before."""
    app, d, _log, _jobs = dep
    t = time.time() - 600
    app.state.put("last_activity", t)
    d.restore_clocks()
    assert d.last_request == d.last_activity == t


def test_a_release_reads_the_serve_before_it_decides(dep, monkeypatch):
    app, d, log, jobs = dep
    stopped = []
    monkeypatch.setattr(app, "_stop_taking_requests", lambda: stopped.append(1))
    d.jobs = {"running": 0, "rows": [], "read_at": time.time(), "error": None, "error_since": None}
    jobs["rows"] = [{"op": "sassrun", "name": "just_sent"}]
    d.release({"what": "studio"})
    wait_until(lambda: bool(d.release_state and d.release_state.get("results")), msg=lambda: repr(d.release_state))
    assert not stopped and not d.release_state["done"], "stopped under a running job"
    jobs["rows"] = []
    wait_until(lambda: bool(stopped), timeout_s=10)
    assert stopped and d.release_state["done"]


def test_a_release_of_all_waits_for_jobs_before_the_router_and_gpus(dep, monkeypatch):
    app, d, log, jobs = dep
    order = []
    monkeypatch.setattr(app, "_stop_taking_requests", lambda: order.append("stop"))
    monkeypatch.setattr(app, "release_router", lambda s, restore=True: order.append("router") or {
        "what": "router", "result": "stopped"})
    monkeypatch.setattr(app, "release_gpus", lambda: order.append("gpus") or [])
    jobs["rows"] = [{"op": "ktime", "name": "llama"}]
    d.release({"what": "all"})
    wait_until(lambda: bool(d.release_state and d.release_state.get("results")), msg=lambda: repr(d.release_state))
    assert order == [], order
    jobs["rows"] = []
    wait_until(lambda: "stop" in order, timeout_s=10, msg=lambda: repr(order))
    assert order == ["router", "gpus", "stop"]


def test_a_request_is_read_again_after_its_reply(dep):
    app, d, log, jobs = dep
    h = d.hooks()
    h.on_request()
    t = time.time()
    d.poll_jobs(t)                                   # before the serve admitted it
    assert d.jobs["running"] == 0
    jobs["rows"] = [{"op": "sassrun", "name": "x"}]  # admitted, answered pending
    h.on_mutation_done()
    d.poll_jobs(t + d.JOB_POLL_S + 1)
    assert d.jobs["running"] == 1


def test_a_passive_container_never_sets_the_active_functions_minimum(dep, monkeypatch):
    app, d, log, jobs = dep
    t = time.time()
    d.last_request = d.last_activity = t - 5 * 60 + 30
    d._request_seq += 1
    jobs["rows"] = [{"op": "ktime", "name": "llama"}]
    d.poll_jobs(t)
    assert d.apply_to_modal(idle_s=0.0)["held"]
    assert _web(log)[-1]["min_containers"] == 1
    p = app.Deployment("WebNP", True)
    p.passive = True
    p.refresh_settings()

    def down(*a, **k):
        raise ConnectionError("the Dict does not answer")
    monkeypatch.setattr(app.state, "get", down)
    log.clear()
    p.apply_to_modal(idle_s=0.0, passive_ok=True)
    assert log == [("WebNP", {"scaledown_window": 60})], log


def test_a_failed_fresh_read_at_a_release_is_busy_not_idle(dep, monkeypatch):
    app, d, log, jobs = dep
    stopped = []
    monkeypatch.setattr(app, "_stop_taking_requests", lambda: stopped.append(1))
    d.jobs = {"running": 0, "rows": [], "read_at": time.time(), "error": None, "error_since": None}
    state = {"down": True}
    real = app.kscope_jobs

    def read(*a, **k):
        if state["down"]:
            raise TimeoutError("the serve did not answer in 3 s")
        return real(*a, **k)
    monkeypatch.setattr(app, "kscope_jobs", read)
    d.release({"what": "studio"})
    wait_until(lambda: bool(d.release_state and d.release_state.get("results")
                            and "can't tell" in d.release_state["results"][-1]["result"]),
               msg=lambda: repr(d.release_state))
    assert not stopped and not d.release_state["done"], "stopped on a read that failed"
    assert "can't tell" in d.release_state["results"][-1]["result"]
    state["down"] = False                            # it answers: no job
    wait_until(lambda: bool(stopped), timeout_s=10)
    assert stopped and d.release_state["done"]


def test_a_release_whose_reads_all_fail_is_refused(dep, monkeypatch):
    app, d, log, jobs = dep
    stopped, routers = [], []
    monkeypatch.setattr(app, "_stop_taking_requests", lambda: stopped.append(1))
    monkeypatch.setattr(app, "release_router", lambda s, restore=True: routers.append(1) or {})
    monkeypatch.setattr(app, "release_gpus", lambda: routers.append(2) or [])
    monkeypatch.setattr(d, "RELEASE_UNKNOWN_S", 0.05, raising=False)

    def read(*a, **k):
        raise TimeoutError("the serve did not answer in 3 s")
    monkeypatch.setattr(app, "kscope_jobs", read)
    d.release({"what": "all"})
    wait_until(lambda: bool(d.release_state.get("done")), timeout_s=10)
    assert d.release_state["done"] and not stopped and not routers and not d.retiring
    last = d.release_state["results"][-1]
    assert last["what"] == "studio" and last["result"].startswith(
        "refused: can't tell whether a job is running; not releasing")
    assert "TimeoutError" in last["result"]


def test_a_release_past_its_hour_never_takes_silence_for_a_running_job(dep, monkeypatch):
    app, d, _log, jobs = dep
    d.release_state = {"what": "all", "started_at": time.time() - d.RELEASE_JOB_WAIT_S + 270, "done": False,
                       "results": []}
    jobs["rows"] = [{"op": "ktime", "name": "llama"}]
    d.stop.set()                                     # so the wait ends once it has said what it waits for
    d._wait_for_jobs([])
    assert "(at most 5 min)" in d.release_state["results"][-1]["result"], "it has no hour of its own"
    d.stop.clear()
    d.release_state["started_at"] -= 300
    assert "stopped anyway" in d._wait_for_jobs([])[0] and d._close_the_door(False) is True
    d.retiring = False
    monkeypatch.setattr(d, "RELEASE_UNKNOWN_S", 0.05)

    def silent(*a, **k):
        raise TimeoutError("the serve did not answer in 3 s")
    monkeypatch.setattr(app, "kscope_jobs", silent)
    assert d._close_the_door(False) is False and not d.retiring
    waited, refused = d._wait_for_jobs([])
    assert waited is None and refused.startswith("refused: can't tell whether a job is running")


class _Answer:
    def __init__(self, body):
        self.body = json.dumps(body).encode()

    def read(self):
        return self.body

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def _until(cond, s=10.0):
    try:
        wait_until(cond, timeout_s=s, poll_s=0.01)
        return True
    except TimeoutError:
        return False


def _slow_offer(app, monkeypatch, jobs, reply=None, exc=None):
    """The serve's answer to the start-up offer, held back until the test lets it go; while it
    runs, the serve lists the offer among its jobs, as /api/lanes does."""
    go, asked, timeouts = threading.Event(), threading.Event(), []

    def urlopen(req, timeout=None):
        timeouts.append(timeout)
        jobs["rows"] = [{"op": "tutorial_offer", "name": None, "lane": "tutorials"}]
        asked.set()
        go.wait(20)
        jobs["rows"] = []
        if exc is not None:
            raise exc
        return _Answer(reply or {"ok": True, "installed": ["bug_hunt"]})
    monkeypatch.setattr(app.urllib.request, "urlopen", urlopen)
    return go, asked, timeouts


def _bare_wake(d, monkeypatch, quiet_s=14 * 3600):
    """A start woken by a request that got a 401 (the door counts no request for it): the
    studio's last request is the one before its last stop."""
    monkeypatch.setattr(d, "JOB_POLL_S", 0.1)
    monkeypatch.setattr(d, "APPLY_RETRY_S", 0.1)
    d._applied_rev = d.settings_rev
    d._settings_at = time.time() + 60                       # no refresh in this window
    d.last_request = d.last_activity = time.time() - quiet_s
    d.actor_key = b"k" * 32


def test_a_bare_wakes_start_up_offer_holds_the_container_until_it_ends(dep, monkeypatch):
    """Modal's window counts the wake's request, and the offer is no request to Modal, so Modal would
    stop the container in the middle of it. Each such cut-off counts toward MAX_ATTEMPTS, so three bare
    wakes would give up a release's tutorials."""
    app, d, log, jobs = dep
    _bare_wake(d, monkeypatch)
    go, asked, _ = _slow_offer(app, monkeypatch, jobs)
    loop = threading.Thread(target=d.loop, daemon=True)
    offer = threading.Thread(target=d.offer_tutorials, daemon=True)
    loop.start()
    offer.start()
    try:
        assert asked.wait(10)
        assert _until(lambda: any(kw.get("min_containers") == 1 for kw in _web(log))), _web(log)
        assert d.hold["held"] and "tutorial" in d.hold["why"], d.hold
        go.set()
        offer.join(10)
        assert d.boot["tutorials"]["state"] == "done"
        assert _until(lambda: _web(log)[-1].get("min_containers") == 0), _web(log)
        assert not d.hold["held"]
    finally:
        go.set()
        d.stop.set()
        loop.join(5)


def test_the_offer_hold_is_capped_and_a_crashing_serve_lets_it_go_at_once(dep, monkeypatch):
    """MAX_ATTEMPTS is there for a serve that fails every offer: such a serve must not keep the
    container up, and a serve that never answers holds it only for the offer's own time limit."""
    import http.client
    app, d, log, jobs = dep
    _bare_wake(d, monkeypatch)
    go, asked, timeouts = _slow_offer(app, monkeypatch, jobs)
    offer = threading.Thread(target=d.offer_tutorials, daemon=True)
    offer.start()
    try:
        assert asked.wait(10)
        assert "tutorial offer" in d.job_hold(time.time())
        cap = timeouts[0]
        assert cap and not d.job_hold(time.time() + cap + 1), "held past the offer's own time limit"
    finally:
        go.set()
        offer.join(10)
    assert d.job_hold(time.time()) is None and not d.apply_to_modal(idle_s=0.0)["held"]
    _slow_offer(app, monkeypatch, jobs, exc=http.client.RemoteDisconnected("gone"))[0].set()
    assert "RemoteDisconnected" in d.offer_tutorials()["error"]
    assert d.job_hold(time.time()) is None and not d.apply_to_modal(idle_s=0.0)["held"]
    assert all(kw.get("min_containers") != 1 for kw in _web(log)), _web(log)


@pytest.mark.parametrize("quiet_s", [14 * 3600, 2 * 3600])
def test_a_start_after_a_container_killed_under_its_offer_does_not_offer(dep, monkeypatch, quiet_s):
    """A container killed mid-offer (its exit handler never ran, so its data lease was not
    released) may leave Modal's minimum at one, so Modal starts another at once. If that start
    offered again, an offer that kills its container could loop before its cut-off count
    reached the saved copy, held by the offer hold or, within 6 h of a request, the job hold."""
    app, d, log, jobs = dep
    _bare_wake(d, monkeypatch, quiet_s)
    d.restart = {"clean": False, "predecessor": {"lease": 3, "released": False}}
    go, asked, _ = _slow_offer(app, monkeypatch, jobs)
    go.set()
    ticks = [0]
    orig_poll = d.poll_jobs
    monkeypatch.setattr(d, "poll_jobs", lambda *a, **k: (ticks.__setitem__(0, ticks[0] + 1), orig_poll(*a, **k))[1])
    loop = threading.Thread(target=d.loop, daemon=True)
    loop.start()
    try:
        rep = d.offer_tutorials()
        assert not asked.is_set() and "not offered" in rep["skipped"], rep
        assert d.boot["tutorials"]["skipped"] == rep["skipped"]
        wait_until(lambda: ticks[0] >= 3)                      # loop ticks: nothing to hold
        assert d.job_hold(time.time()) is None
        assert all(kw.get("min_containers") != 1 for kw in _web(log)), _web(log)
    finally:
        d.stop.set()
        loop.join(5)
    d.restart = {"clean": False, "predecessor": {"lease": 3, "released": True,
                                                  "final_save": "the Volume commit failed"}}
    asked.clear()
    assert d.offer_tutorials()["installed"] and asked.is_set(), \
        "an exit handler that ran, though its save failed, was no kill"


class _Killed(BaseException):
    """The container stops under its offer: nothing after the post runs (no handler of the
    studio's catches a BaseException, and the count it wrote before posting stays)."""


def _seed_set(app, monkeypatch, tmp_path, digest):
    """The image's seed, whose offered record names the tutorial set its bake baked."""
    seed = tmp_path / f"seed-{digest[:4]}"
    (seed / "data").mkdir(parents=True, exist_ok=True)
    (seed / "data" / app.OFFERED_FILE).write_text(json.dumps(
        {"schema": app.OFFERED_SCHEMA, "set": digest, "names": []}))
    monkeypatch.setattr(app, "SEED_DIR", str(seed))


def _wake(app, monkeypatch, released, kill=False, exc=None, reply=None):
    """One start of a fresh container over the deployment's state Dict, after a predecessor
    that released its data lease or not -> (whether it posted the offer, its report)."""
    d = app.Deployment("Web", False)
    d.refresh_settings()
    d.procs["kscope"] = object()
    d.actor_key = b"k" * 32
    d.restart = {"clean": released, "predecessor": {"lease": 1, "released": released}}
    asked = []

    def urlopen(req, timeout=None):
        asked.append(req)
        if kill:
            raise _Killed()
        if exc is not None:
            raise exc
        return _Answer(reply or {"ok": True, "installed": ["bug_hunt"]})
    monkeypatch.setattr(app.urllib.request, "urlopen", urlopen)
    try:
        rep = d.offer_tutorials()
    except _Killed:
        rep = None
    return bool(asked), rep


def test_an_offer_that_kills_its_container_is_tried_three_times_per_tutorial_set(dep, monkeypatch, tmp_path):
    """The serve's count of cut-off offers lives on the Volume, so an offer that kills
    its container never counts there. The studio counts each attempt in its state Dict before
    posting it, and stops offering the set on wake after MAX_ATTEMPTS that got no answer."""
    app, _d, _log, _jobs = dep
    monkeypatch.setenv("KSCOPE_BUILT_AT", "2026-10-18T00:00:00Z")
    _seed_set(app, monkeypatch, tmp_path, "a" * 64)
    posted = []
    for wake in range(9):
        # the container that died left its lease unreleased; the one that skipped released it
        released = wake % 2 == 0
        asked, rep = _wake(app, monkeypatch, released, kill=True)
        posted.append(asked)
        if not asked:
            assert "not offered" in rep["skipped"], rep
    assert posted == [True, False, True, False, True, False, False, False, False], posted
    assert app.state.get(app.OFFER_TRIES_KEY)["n"] == app.OFFER_MAX_TRIES
    asked, rep = _wake(app, monkeypatch, True)
    assert not asked and "no longer offers them" in rep["skipped"], rep
    assert "aaaaaaaaaaaa" in rep["skipped"]
    _seed_set(app, monkeypatch, tmp_path, "b" * 64)          # a release with a new tutorial set
    asked, rep = _wake(app, monkeypatch, True)
    assert asked and rep["installed"], rep
    assert app.state.get(app.OFFER_TRIES_KEY) is None, "an answered offer clears the count"
    for _ in range(3):
        _wake(app, monkeypatch, True, kill=True)
    assert not _wake(app, monkeypatch, True)[0]
    monkeypatch.setenv("KSCOPE_BUILT_AT", "2026-10-19T00:00:00Z")   # a fix release, same set
    assert _wake(app, monkeypatch, True)[0], "a new image tries the same set again"


def test_only_an_offer_left_without_an_answer_keeps_its_count(dep, monkeypatch, tmp_path, capsys):
    """A time-out keeps the attempt, as a kill does. An offer that failed at once (a refused
    connection, an error reply) left its container up, so it takes its attempt back, and an
    offer the serve answered clears the count."""
    import urllib.error
    app, _d, _log, _jobs = dep
    _seed_set(app, monkeypatch, tmp_path, "c" * 64)

    def n():
        got = app.state.get(app.OFFER_TRIES_KEY)
        return got and got["n"]
    assert _wake(app, monkeypatch, True, exc=TimeoutError("timed out"))[0] and n() == 1
    assert "offer 1 of 3" in capsys.readouterr().out
    _wake(app, monkeypatch, True, exc=urllib.error.URLError(TimeoutError("timed out")))
    assert n() == 2
    _wake(app, monkeypatch, True, exc=urllib.error.URLError(ConnectionRefusedError(111, "refused")))
    assert n() == 2, "a refused connection is no kill"
    _wake(app, monkeypatch, True, exc=urllib.error.HTTPError(
        "http://127.0.0.1:8321/api/tutorial_offer", 500, "Internal Server Error", {}, None))
    assert n() == 2, "an HTTP error is an answer"
    import http.client
    _wake(app, monkeypatch, True, exc=http.client.RemoteDisconnected("gone"))
    assert n() == 2, "a serve that dropped the connection left its container up"
    _wake(app, monkeypatch, True, reply={"ok": False, "error": "TutorialError: build_failed"})
    assert n() == 2, "an error the serve answered is no kill"
    _wake(app, monkeypatch, True, reply={"ok": True, "skipped": "this tutorial set was offered already"})
    assert n() is None
    _wake(app, monkeypatch, True, exc=ConnectionRefusedError(111, "refused"))
    assert n() is None


def test_an_answered_offer_retries_clearing_its_count(dep, monkeypatch, tmp_path):
    """A count left at three after an answered offer blocks every later start of the
    image, so a failed clear is tried again."""
    app, d, _log, _jobs = dep
    _seed_set(app, monkeypatch, tmp_path, "e" * 64)
    monkeypatch.setattr(app.Deployment, "OFFER_COUNT_RETRY_S", 0.01)
    for _ in range(2):
        _wake(app, monkeypatch, True, kill=True)
    real_pop, fails = app.state.pop, []

    def pop(k, *a):
        if k == app.OFFER_TRIES_KEY and len(fails) < 2:
            fails.append(k)
            raise ConnectionError("the Dict is unreachable")
        return real_pop(k, *a)
    monkeypatch.setattr(app.state, "pop", pop)
    assert _wake(app, monkeypatch, True)[0]
    assert len(fails) == 2 and app.state.get(app.OFFER_TRIES_KEY) is None
    assert _wake(app, monkeypatch, True)[0], "the next start offers"


def test_an_offer_whose_attempt_cannot_be_counted_is_not_posted(dep, monkeypatch, tmp_path):
    app, _d, _log, _jobs = dep
    _seed_set(app, monkeypatch, tmp_path, "d" * 64)

    def broken(*a, **k):
        raise ConnectionError("the Dict is unreachable")
    monkeypatch.setattr(app.state, "put", broken)
    asked, rep = _wake(app, monkeypatch, True)
    assert not asked and "could not be counted" in rep["skipped"] and "unreachable" in rep["skipped"]


def test_the_studio_reads_the_seed_record_the_tutorial_bake_writes(dep, tmp_path):
    """The studio keys its count on the set the image's bake recorded; the serve's offer
    computes the same digest, and both bound a set by the same number of attempts."""
    from lineinfo_split import tutorial, tutorial_bundle
    app = dep[0]
    assert app.OFFER_MAX_TRIES == tutorial_bundle.MAX_ATTEMPTS
    assert (app.OFFERED_FILE, app.OFFERED_SCHEMA) == (tutorial_bundle.OFFERED_FILE,
                                                      tutorial_bundle.OFFERED_SCHEMA)
    empty = tmp_path / "tutorials"
    empty.mkdir()
    tutorial.bake(tmp_path / "seed", "sm_103a", tutorial_dir=empty)
    assert app.tutorial_set(str(tmp_path / "seed")) == tutorial.set_hash(empty)
    assert app.tutorial_set(str(tmp_path / "none")) is None


def test_the_guard_leaves_a_running_offers_hold_alone(dep, monkeypatch):
    """With warm_minutes above 60 the guard cron drops every minimum once the studio looks
    idle; a bare wake after a long quiet spell looks idle, so the offer tells it otherwise."""
    app, d, log, jobs = dep
    app.state.put("settings:1", dict(app.DEFAULTS, warm_minutes=120))
    monkeypatch.setattr(app, "GUARD_SCHEDULED", True)
    d.refresh_settings()
    _bare_wake(d, monkeypatch)
    app.state.put("last_activity", d.last_activity)
    go, asked, _ = _slow_offer(app, monkeypatch, jobs)
    offer = threading.Thread(target=d.offer_tutorials, daemon=True)
    offer.start()
    try:
        assert asked.wait(10)
        assert d.apply_to_modal(idle_s=time.time() - d.activity_at(time.time()))["held"]
        out = app.guard_body()
        assert not out["released"] and "offer" in out["offer"], out
        assert _web(log)[-1]["min_containers"] == 1, _web(log)
    finally:
        go.set()
        offer.join(10)
    assert app.guard_body()["released"], "the offer ended: an idle studio is let go again"
    assert _web(log)[-1] == {"min_containers": 0, "scaledown_window": 60}


def test_the_loop_puts_back_an_offer_hold_that_something_else_dropped(dep, monkeypatch):
    """A dropped hold (the guard's late write, below) left the loop's cached hold saying held,
    so nothing put it back while the offer ran."""
    app, d, log, jobs = dep
    _bare_wake(d, monkeypatch)
    monkeypatch.setattr(d, "APPLY_EVERY_S", 0.3)
    go, asked, _ = _slow_offer(app, monkeypatch, jobs)
    loop = threading.Thread(target=d.loop, daemon=True)
    offer = threading.Thread(target=d.offer_tutorials, daemon=True)
    loop.start()
    offer.start()
    try:
        assert asked.wait(10)
        assert _until(lambda: _web(log) and _web(log)[-1].get("min_containers") == 1), _web(log)
        app.modal.Cls.from_name(app.APP_NAME, "Web")().update_autoscaler(   # the guard's write
            min_containers=0, scaledown_window=60)
        assert _until(lambda: _web(log)[-1].get("min_containers") == 1), _web(log)
    finally:
        go.set()
        offer.join(10)
        d.stop.set()
        loop.join(5)


def test_a_guard_that_read_no_offer_puts_back_the_hold_of_one_that_began_meanwhile(dep, monkeypatch):
    """The guard read no offer key, the offer then wrote it and set its hold, and
    the guard's late write dropped it. The guard reads the key again after its write."""
    app, d, log, jobs = dep
    app.state.put("settings:1", dict(app.DEFAULTS, warm_minutes=120))
    monkeypatch.setattr(app, "GUARD_SCHEDULED", True)
    d.refresh_settings()
    _bare_wake(d, monkeypatch)
    app.state.put("last_activity", d.last_activity)
    go, asked, _ = _slow_offer(app, monkeypatch, jobs)
    real_get, reads = app.state.get, []

    def get(k, *a):
        if k == app.OFFER_HOLD_KEY:
            reads.append(k)
            if len(reads) == 1:                   # the guard's first read, before the offer
                return None
        return real_get(k, *a)
    monkeypatch.setattr(app.state, "get", get)
    offer = threading.Thread(target=d.offer_tutorials, daemon=True)
    offer.start()
    try:
        assert asked.wait(10)
        assert d.apply_to_modal(idle_s=time.time() - d.activity_at(time.time()))["held"]
        out = app.guard_body()
        assert not out["released"] and "began during" in out["offer"], out
        assert _web(log)[-1] == {"min_containers": 1}, _web(log)
    finally:
        go.set()
        offer.join(10)


def _leave_unsaved(d):
    """What a failed save of three files leaves behind (_app_sync.py)."""
    d._not_good("the Volume commit failed: Volume busy", time.time())
    d._unsaved = {"files": 3, "bytes": 12 << 10}


def _saved_after_all(d):
    d._dirty_since = d._retry_at = d._save_error = None
    d._unsaved = {"files": 0, "bytes": 0}


def test_unsaved_work_keeps_an_idle_studio_up_for_five_minutes_at_most(dep):
    app, d, _log, _jobs = dep
    t = time.time()
    d.last_request = d.last_activity = t
    stops_at = t + 5 * 60                            # Modal's window after the last request
    assert d.unsaved_hold(stops_at) is None, "everything is saved"
    _leave_unsaved(d)
    assert d.unsaved_hold(t + 60) is None, "the request's own window still keeps it up"
    why, until = d.unsaved_hold(stops_at - 1)
    assert until == stops_at + 5 * 60
    assert why.startswith("3 files (12 KB) are not saved yet (the Volume commit failed: Volume busy)")
    assert app._utc(until, stops_at - 1) in why
    assert d.hold_wanted(until - 1, 0.0) and not d.hold_wanted(until, 0.0)


def test_the_hold_for_unsaved_work_ends_with_the_save_the_setting_or_the_limit(dep, monkeypatch):
    _app, d, _log, _jobs = dep
    t = time.time()
    d.last_request = d.last_activity = t - 5 * 60
    _leave_unsaved(d)
    assert d.unsaved_hold(t)
    with monkeypatch.context() as m:
        m.setattr(d, "UNSAVED_HOLD_MAX_S", 0)        # the one constant that removes the wait
        assert d.unsaved_hold(t) is None
    d.settings = dict(d.settings, persist_mode="off")
    assert d.unsaved_hold(t) is None, "the owner turned saving off"
    d.settings = dict(d.settings, persist_mode="essentials")
    assert d.unsaved_hold(t)
    _saved_after_all(d)
    assert d.unsaved_hold(t) is None


def test_the_loop_holds_an_idle_studio_until_its_work_is_saved(dep, monkeypatch):
    _app, d, log, _jobs = dep
    monkeypatch.setattr(d, "APPLY_RETRY_S", 0.1)
    d._applied_rev = d.settings_rev
    d._settings_at = time.time() + 60                       # no refresh in this window
    d.last_request = d.last_activity = time.time() - 5 * 60 + 20
    _leave_unsaved(d)
    loop = threading.Thread(target=d.loop, daemon=True)
    loop.start()
    try:
        assert _until(lambda: _web(log) and _web(log)[-1].get("min_containers") == 1), _web(log)
        assert _until(lambda: "not saved yet" in (d.hold["why"] or "")), d.hold
        _saved_after_all(d)
        assert _until(lambda: _web(log)[-1].get("min_containers") == 0), _web(log)
    finally:
        d.stop.set()
        loop.join(5)


def test_the_guard_leaves_the_hold_for_unsaved_work_alone(dep, monkeypatch):
    app, d, log, _jobs = dep
    app.state.put("settings:1", dict(app.DEFAULTS, warm_minutes=120))
    monkeypatch.setattr(app, "GUARD_SCHEDULED", True)
    d.refresh_settings()

    def idle_for(minutes):
        d.last_request = d.last_activity = time.time() - minutes * 60
        app.state.put("last_activity", d.last_activity)
        return minutes * 60
    idle = idle_for(124)                             # past warm_minutes, and within the 5 minutes for the save
    _leave_unsaved(d)
    assert d.apply_to_modal(idle_s=idle)["held"]
    out = app.guard_body()
    assert not out["released"] and out["unsaved"].startswith("unsaved work holds the container up to"), out
    assert _web(log)[-1]["min_containers"] == 1, _web(log)
    assert not d.apply_to_modal(idle_s=idle_for(126))["held"], "saving failed for 5 minutes"
    idle_for(135)                                    # past the guard's 10 minutes more
    assert app.guard_body()["released"], "an idle studio is let go again"
