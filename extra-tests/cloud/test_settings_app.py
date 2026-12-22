import json
import os
import sys
import threading
import time
import types

from test_lease import FakeDict
from module_clock import Clock

import pytest

modal = pytest.importorskip("modal")


class Vol:
    def commit(self):
        pass

    def reload(self):
        pass


@pytest.fixture()
def dep(tmp_path, monkeypatch):
    monkeypatch.setattr(modal, "is_local", lambda: False)   # no image build
    monkeypatch.setenv("KG_STUDIO_TOKENS_JSON", json.dumps({"owner": "o" * 32, "agents": {}}))
    import app
    monkeypatch.setattr(app, "STATE", str(tmp_path / "state"))
    monkeypatch.setattr(app, "VOL", str(tmp_path / "vol"))
    monkeypatch.setattr(app, "state", FakeDict())
    monkeypatch.setattr(app, "data_vol", Vol())
    monkeypatch.setattr(app, "apply_autoscaler", lambda s, idle_s=0.0, **k: {})
    real_router = app.apply_kbox_router          # (its own test calls it with a fake Modal)
    monkeypatch.setattr(app, "apply_kbox_router", lambda s: {"managed": False, "why": "test"})
    app._real_apply_kbox_router = real_router
    os.makedirs(f"{app.STATE}/data")
    from lineinfo_split import items
    items.prepare(f"{app.STATE}/data")
    for name in ("k1.json", "k2.json"):
        (tmp_path / "state" / "data" / name).write_text("{}")
    app.state.put("settings:1", dict(app.DEFAULTS, persist_mode="full"))
    app.state.put("settings_n", 1)
    d = app.Deployment("Web", False)
    d.holds_lease = lambda: True
    d.refresh_settings()
    assert d.sync()["changed"]
    return app, d


def saved(app):
    root = f"{app.VOL}/kscope-items-v2"
    return sorted(f for _, _, fs in os.walk(root) for f in fs) if os.path.isdir(root) else []


def delete(d):
    return d.delete_saved({"confirm": "delete the saved copy"})


def test_a_console_form_from_before_a_deletion_is_refused(dep):
    app, d = dep
    st = d.status()
    form = dict(st["settings"], warm_minutes=30, if_rev=st["settings_rev"])
    before = saved(app)
    assert {'k1.json', 'k2.json'} <= set(before)
    assert delete(d)["deleted_files"] == len(before) and saved(app) == []
    with pytest.raises(app.StaleSettings) as e:
        d.update_settings(form)
    assert e.value.http_status == 409
    assert d.settings["persist_mode"] == "off" and saved(app) == []
    d.sync(final=True)
    assert saved(app) == []
    st = d.status()
    out = d.update_settings(dict(st["settings"], warm_minutes=30, if_rev=st["settings_rev"]))
    assert out["settings"]["persist_mode"] == "off" and out["settings"]["warm_minutes"] == 30


def test_a_save_without_if_rev_is_refused(dep):
    app, d = dep
    form = dict(d.status()["settings"], warm_minutes=30)
    delete(d)
    with pytest.raises(ValueError) as e:
        d.update_settings(form)
    assert "if_rev" in str(e.value) and not isinstance(e.value, app.StaleSettings)
    assert d.settings["persist_mode"] == "off"
    d.sync(final=True)
    assert saved(app) == []


def test_a_merge_keeps_what_the_save_does_not_name(dep):
    app, d = dep
    delete(d)
    out = d.update_settings({"warm_minutes": 30, "if_rev": d.status()["settings_rev"]})
    assert out["settings"]["persist_mode"] == "off" and out["settings"]["warm_minutes"] == 30


def test_a_slow_refresh_does_not_undo_a_deletion(dep):
    app, d = dep
    stale = app.load_settings_rev()             # read before the deletion ...
    delete(d)
    d.adopt_settings(*stale)                    # ... landing after it
    assert d.settings["persist_mode"] == "off"
    d.sync(final=True)
    assert saved(app) == []


def test_turning_saving_on_again_on_current_settings_saves(dep):
    app, d = dep
    delete(d)
    st = d.status()
    d.update_settings({"persist_mode": "essentials", "if_rev": st["settings_rev"]})
    assert {'k1.json', 'k2.json'} <= set(saved(app))


def test_if_rev_must_be_a_revision(dep):
    app, d = dep
    for bad in (True, "1", 1.0, None):
        with pytest.raises(ValueError) as e:
            d.update_settings({"warm_minutes": 9} if bad is None else
                              {"warm_minutes": 9, "if_rev": bad})
        assert not isinstance(e.value, app.StaleSettings)


def test_the_loop_applies_a_change_another_container_made(dep, monkeypatch):
    import threading
    import time
    app, d = dep
    applied = []
    monkeypatch.setattr(app, "apply_autoscaler",
                        lambda s, idle_s=0.0, **k: applied.append(s["warm_minutes"]) or {})
    d._applied_rev = d.settings_rev
    app.write_settings(lambda cur, n: dict(cur, warm_minutes=40))   # the other container
    d._settings_at = 0.0
    t = threading.Thread(target=d.loop, daemon=True)
    t.start()
    end = time.time() + 10
    while not applied and time.time() < end:
        time.sleep(0.1)
    d.stop.set()
    t.join(5)
    assert applied and applied[-1] == 40 and d._applied_rev == d.settings_rev


def test_only_the_active_container_sets_the_autoscaler(dep, monkeypatch):
    app, d = dep
    applied = []
    monkeypatch.setattr(app, "apply_autoscaler",
                        lambda s, idle_s=0.0, **k: applied.append(s["warm_minutes"]) or {"set": 1})
    p = app.Deployment("WebNP", True)
    p.passive = True
    p.refresh_settings()
    out = p.update_settings({"warm_minutes": 20, "if_rev": p.status()["settings_rev"]})
    assert "deferred" in out["autoscaler"] and applied == []
    assert d.update_settings({"warm_minutes": 25, "if_rev": d.status()["settings_rev"]})["autoscaler"]["set"] == 1
    assert applied == [25]


def test_a_failing_autoscaler_call_is_not_retried_every_second(dep, monkeypatch):
    import threading
    import time
    app, d = dep
    calls = []

    def fail(s, idle_s=0.0, **k):
        calls.append(1)
        raise RuntimeError("Modal API down")
    monkeypatch.setattr(app, "apply_autoscaler", fail)
    d._settings_at = time.time()                # no refresh in this window
    t = threading.Thread(target=d.loop, daemon=True)
    t.start()
    time.sleep(3.5)
    d.stop.set()
    t.join(5)
    assert len(calls) == 1 and d._applied_rev is None


def test_a_failing_autoscaler_call_is_retried(dep, monkeypatch):
    import threading
    import time
    app, d = dep
    calls = []

    def fail(s, idle_s=0.0, **k):
        calls.append(1)
        raise RuntimeError("Modal API down")
    monkeypatch.setattr(app, "apply_autoscaler", fail)
    d.APPLY_RETRY_S = 0.5
    d._settings_at = time.time()
    t = threading.Thread(target=d.loop, daemon=True)
    t.start()
    time.sleep(3.5)
    d.stop.set()
    t.join(5)
    assert 2 <= len(calls) <= 4


def test_a_switch_saved_on_the_other_function_reaches_modal(dep, monkeypatch):
    import threading
    import time
    app, d = dep
    applied = []
    monkeypatch.setattr(app, "apply_autoscaler",
                        lambda s, idle_s=0.0, **k: applied.append(s["nonpreemptible"]) or {})
    monkeypatch.setattr(app, "_stop_taking_requests", lambda: None)
    d._applied_rev = d.settings_rev
    p = app.Deployment("WebNP", True)
    p.passive = True
    p.refresh_settings()
    with pytest.raises(ValueError, match="only the active web function's container can switch"):
        p.update_settings({"nonpreemptible": True, "if_rev": p.status()["settings_rev"]})
    app.write_settings(lambda cur, n: dict(cur, nonpreemptible=True))        # as a container of an older release does
    assert applied == []
    d._settings_at = 0.0
    t = threading.Thread(target=d.loop, daemon=True)
    t.start()
    end = time.time() + 10
    while not d.retiring and time.time() < end:
        time.sleep(0.1)
    d.stop.set()
    t.join(5)
    assert d.retiring and applied == [True]


def test_a_save_whose_apply_fails_is_still_saved(dep, monkeypatch):
    app, d = dep

    def fail(s, idle_s=0.0, **k):
        raise RuntimeError("Modal API down")
    monkeypatch.setattr(app, "apply_autoscaler", fail)
    out = d.update_settings({"warm_minutes": 30, "if_rev": d.status()["settings_rev"]})
    assert out["settings"]["warm_minutes"] == 30 and "Modal API down" in out["autoscaler"]["error"]
    assert d._applied_rev != d.settings_rev          # the loop retries


def test_the_periodic_re_apply_leaves_an_idle_container_to_the_guard(dep, monkeypatch):
    import threading
    import time
    app, d = dep
    applied = []
    monkeypatch.setattr(app, "apply_autoscaler", lambda s, idle_s=0.0, **k: applied.append(idle_s) or {})
    d.APPLY_EVERY_S = 0.5
    d._applied_rev = d.settings_rev
    d._settings_at = time.time() + 60                   # no refresh in this window
    for idle, want in ((d.settings["warm_minutes"] * 60 + 700, 0), (0, 1)):
        applied.clear()
        d.last_activity = time.time() - idle
        d.stop.clear()
        t = threading.Thread(target=d.loop, daemon=True)
        t.start()
        time.sleep(2.2)
        d.stop.set()
        t.join(5)
        assert (len(applied) >= 1) == bool(want), (idle, applied)


def test_kbox_router_is_validated(dep):
    app, d = dep
    with pytest.raises(ValueError):
        d.update_settings({"kbox_router": "sometimes", "if_rev": d.status()["settings_rev"]})
    out = d.update_settings({"kbox_router": "always-on", "if_rev": d.status()["settings_rev"]})
    assert out["settings"]["kbox_router"] == "always-on"


class _Fn:
    def __init__(self, url, calls):
        self.url, self.calls = url, calls

    def get_web_url(self):
        return self.url

    def update_autoscaler(self, **kw):
        self.calls.append(kw)


def test_the_kbox_router_is_set_only_in_this_workspace(dep, monkeypatch):
    app, d = dep
    calls = []
    url = "https://example--kernelbox-mcp-server.modal.run"
    monkeypatch.setattr(app.modal.Function, "from_name", lambda a, f: _Fn(url, calls))
    monkeypatch.setenv("KBOX_MCP_URL", url + "/mcp")
    s = dict(app.DEFAULTS)
    router = app._real_apply_kbox_router
    assert router(s) == {"managed": True, "router": "scale-to-zero", "min_containers": 0, "idle_min": 3}
    assert router(dict(s, kbox_router="always-on"))["min_containers"] == 1
    assert calls == [{"min_containers": 0, "scaledown_window": 180}, {"min_containers": 1}]
    monkeypatch.setenv("KBOX_MCP_URL", "https://example-2--kernelbox-mcp-server.modal.run/mcp")
    out = router(s)
    assert out["managed"] is False and len(calls) == 2

    def missing(a, f):
        raise app.modal.exception.NotFoundError("no app")
    monkeypatch.setattr(app.modal.Function, "from_name", missing)
    assert router(s)["managed"] is False


def test_a_failing_kbox_router_does_not_stop_the_studio_apply(dep, monkeypatch):
    app, d = dep
    applied = []
    monkeypatch.setattr(app, "apply_autoscaler", lambda s, idle_s=0.0, **k: applied.append(1) or {"set": 1})

    def boom(s):
        raise RuntimeError("Modal API down")
    monkeypatch.setattr(app, "apply_kbox_router", boom)
    out = d.apply_to_modal(idle_s=0.0)
    assert applied == [1] and out["kbox_router"]["managed"] is None
    assert d.status()["kbox_router"]["why"].startswith("RuntimeError")


def test_the_router_idle_time_is_validated(dep):
    app, d = dep
    for bad in (0, 61, "5", True):
        with pytest.raises(ValueError):
            d.update_settings({"kbox_router_idle_min": bad, "if_rev": d.status()["settings_rev"]})
    out = d.update_settings({"kbox_router_idle_min": 12, "if_rev": d.status()["settings_rev"]})
    assert out["settings"]["kbox_router_idle_min"] == 12


def test_the_memory_request_is_validated(dep):
    app, d = dep
    for bad in (3, 33, 4.5, "8", True, None):
        with pytest.raises(ValueError, match="memory_request_gib is a whole number of GiB, 4..32"):
            app.check_settings({"memory_request_gib": bad}, dict(app.DEFAULTS))
        with pytest.raises(ValueError):
            d.update_settings({"memory_request_gib": bad, "if_rev": d.status()["settings_rev"]})
    for good in (4, 32):
        assert app.check_settings({"memory_request_gib": good}, dict(app.DEFAULTS))["memory_request_gib"] == good
    out = d.update_settings({"memory_request_gib": 16, "if_rev": d.status()["settings_rev"]})
    assert out["settings"]["memory_request_gib"] == 16 and app.load_settings()["memory_request_gib"] == 16


def test_the_status_says_the_memory_request_and_when_a_change_applies(dep, monkeypatch):
    app, d = dep
    dflt = app.MEMORY_REQUEST_DEFAULT_GIB
    monkeypatch.setattr(app, "MEMORY_REQUEST_GIB", dflt)           # what this container's deploy asked
    st = d.status()
    assert st["memory"] == {"request_gib": dflt, "limit_gib": 32, "setting_gib": dflt}, "no note: nothing pending"
    assert st["limits"]["memory_request_gib"] == [4, 32]
    st = d.update_settings({"memory_request_gib": 16, "if_rev": st["settings_rev"]})
    m = st["memory"]
    assert (m["request_gib"], m["setting_gib"]) == (dflt, 16)
    assert m["note"] == ("the setting (16 GiB) applies at the next update: run "
                         "`uv run deploy.py` with the same environment")
    monkeypatch.setattr(app, "MEMORY_REQUEST_GIB", 16)             # the next update deployed it
    assert "note" not in d.status()["memory"]


def test_an_installers_memory_request_on_lost_settings_still_brings_the_copy_back(dep):
    import versioned
    app, d = dep
    delete(d)                                                       # saving off, in the copy too
    _expire(app)

    def seed(cur, n):                                               # bootstrap.write_memory_request
        return {**(cur or {}), "memory_request_gib": 16}
    versioned.Versioned(app.state, "settings").update(seed)
    d2 = app.Deployment("Web", False)
    d2.holds_lease = lambda: True
    assert d2.recover_settings()
    got = d2.current_settings()
    assert got["persist_mode"] == "off" and got["memory_request_gib"] == 16
    assert app.load_settings() == got and d2.settings_rev == 2
    assert not d2.recover_settings(), "only once: the Dict now has them all"
    versioned.Versioned(app.state, "settings").update(lambda cur, n: {**cur, "memory_request_gib": 8})
    assert not app.Deployment("Web", False).recover_settings()
    assert app.load_settings()["persist_mode"] == "off"


def _copy_on_volume(app, d, **settings):
    os.makedirs(os.path.dirname(d._settings_copy_path()), exist_ok=True)
    with open(d._settings_copy_path(), "w") as f:
        json.dump({"settings": dict(app.DEFAULTS, **settings)}, f)


def _seed(app, gib=16):
    import versioned
    versioned.Versioned(app.state, "settings").update(lambda cur, n: {**(cur or {}), "memory_request_gib": gib})


def test_an_installer_seed_landing_during_the_restore_still_restores_the_copy(dep, monkeypatch):
    app, d = dep
    _copy_on_volume(app, d, persist_mode="full", warm_minutes=42)
    _expire(app)
    monkeypatch.setattr(app.data_vol, "reload", lambda: _seed(app), raising=False)
    d2 = app.Deployment("Web", False)
    assert d2.recover_settings()
    got = app.load_settings()
    assert (got["persist_mode"], got["warm_minutes"], got["memory_request_gib"]) == ("full", 42, 16)
    assert d2.current_settings() == got


def test_whole_settings_landing_during_the_restore_are_kept(dep, monkeypatch):
    app, d = dep
    _copy_on_volume(app, d, persist_mode="full", warm_minutes=42)
    _expire(app)
    monkeypatch.setattr(app.data_vol, "reload", lambda: app.write_settings(
        lambda cur, n: dict(cur, warm_minutes=43)), raising=False)
    d2 = app.Deployment("Web", False)
    assert not d2.recover_settings(), "another writer got there first: its settings stand"
    n, got = app.load_settings_rev()
    assert n == 1 and got["warm_minutes"] == 43 and got["persist_mode"] == "essentials"
    assert d2._settings_copied["warm_minutes"] == 42, "the Volume still holds the old copy"


def test_the_volume_copy_gets_the_installers_request_after_a_restore(dep):
    app, d = dep
    _copy_on_volume(app, d, persist_mode="full", memory_request_gib=8)
    _expire(app)
    _seed(app, 16)
    d2 = app.Deployment("Web", False)
    assert d2.recover_settings() and d2.current_settings()["memory_request_gib"] == 16
    assert d2.write_settings_copy(), "the Volume's copy is older than the settings"
    with open(d2._settings_copy_path()) as f:
        assert json.load(f)["settings"]["memory_request_gib"] == 16


class _Stats:
    def __init__(self, runners, running=0):
        self.num_total_runners, self.num_running_inputs = runners, running


class _Pool:
    def __init__(self, runners, busy=False):
        self.runners, self.busy, self.windows = runners, busy, []

    def get_current_stats(self):
        return _Stats(self.runners, 1 if self.busy else 0)

    def update_autoscaler(self, **kw):
        self.windows.append(kw)
        if kw.get("scaledown_window") == 2 and not self.busy:
            self.runners = 0


@pytest.fixture()
def kbox(dep, monkeypatch):
    app, d = dep
    monkeypatch.setattr(app, "DRAIN_POLL_S", 0)
    monkeypatch.setattr(app.Deployment, "STOP_AFTER_ANSWER_S", 0)
    monkeypatch.setattr(app, "RELEASE_WAIT_S", 90.0)
    router = _Pool(1)
    monkeypatch.setattr(app, "_kbox_router_fn", lambda: (router, None))
    monkeypatch.setattr(app, "kbox_busy", lambda: {"gpu_running": 0, "gpu_waiting": 0, "campaigns": 0})
    return app, d, router


def test_release_the_router_now_then_its_idle_time_comes_back(kbox):
    app, d, router = kbox
    out = app.release_router(dict(app.DEFAULTS))
    assert out["result"] == "stopped"
    assert router.windows == [{"min_containers": 0, "scaledown_window": 2},
                              {"min_containers": 0, "scaledown_window": 180}]
    assert app.release_router(dict(app.DEFAULTS, kbox_router="always-on"))["result"].startswith("kept")


def test_a_busy_pool_is_not_cut_off(kbox):
    app, d, router = kbox
    router.busy = True
    app.RELEASE_WAIT_S = 0.2
    out = app.release_router(dict(app.DEFAULTS))
    assert out["result"].startswith("not stopped") and router.windows[-1]["scaledown_window"] == 180


def test_release_gpus_restores_each_pools_window(kbox, monkeypatch):
    app, d, router = kbox
    # KernelBox's "H100" is Modal's strict "H100!" pool, whose window record has that key too
    pools = {"H100!": _Pool(1), "B200": _Pool(0)}

    class _Cls:
        def __init__(self, gpu=None):
            self.gpu = gpu

        def with_options(self, gpu):
            return _Cls(gpu)

        def __call__(self):
            p = pools[self.gpu]
            p.run_batch = p                      # run_batch.get_current_stats
            return p
    monkeypatch.setattr(app.modal.Cls, "from_name", lambda a, c: _Cls())
    monkeypatch.setattr(app.modal.Dict, "from_name",
                        lambda n, create_if_missing=False: {"TrustedGpu:H100!": {"window_s": 120}})
    monkeypatch.setattr(app, "_kbox_gpu_types", lambda: ["H100", "B200"])
    out = {r["what"]: r["result"] for r in app.release_gpus()}
    assert out == {"GPU H100": "stopped", "GPU B200": "nothing running"}
    assert pools["H100!"].windows == [{"scaledown_window": 2}, {"scaledown_window": 120}]
    assert pools["B200"].windows == []


def test_kbox_gpu_types_are_the_catalogs_and_a_missing_catalog_refuses(kbox, monkeypatch, tmp_path):
    """release_gpus drains every GPU type of KernelBox's catalog. A catalog it could not read
    used to give no types, so a release stopped nothing and still looked done; now the
    catalog's own error names the file, and the release step reports it."""
    app, _d, _router = kbox
    from kerneltools import data_files, gpu_catalog
    types = app._kbox_gpu_types()
    assert types == list(gpu_catalog.catalog_gpu_types()) and "H100" in types
    monkeypatch.setattr(data_files, "DATA_DIR", tmp_path)
    gpu_catalog.load_catalog.cache_clear()      # a failed load is not cached, so no reset after
    with pytest.raises(gpu_catalog.GpuCatalogError, match="gpu_catalog.json"):
        app._kbox_gpu_types()
    monkeypatch.setattr(app.modal.Dict, "from_name", lambda n, create_if_missing=False: {})
    with pytest.raises(gpu_catalog.GpuCatalogError):
        app.release_gpus()


def test_release_gpus_puts_back_kernelboxs_default_not_a_window_its_deploy_reset(kbox, monkeypatch):
    """KernelBox's trusted pools idle a few seconds by default. A release gives a pool with no record that default,
    and also one whose record is older than KernelBox's last deploy, which reset its window."""
    from kernelbox import gpu_app_state, modal_sandbox
    app, d, router = kbox
    assert app.KBOX_GPU_IDLE_DEFAULT_S == modal_sandbox.TRUSTED_GPU_SCALEDOWN
    assert (app.KBOX_GPU_APP, app.KBOX_GPU_WARM_DICT, app.KBOX_GPU_DEPLOY) == (
        gpu_app_state.GPU_APP_NAME, modal_sandbox.GPU_WARM_STATE_DICT,
        (gpu_app_state.STATE_DICT, gpu_app_state.READY_KEY, gpu_app_state.STATE_KEY))
    pools = {"H100!": _Pool(1), "B200": _Pool(1), "L4": _Pool(1)}

    class _Cls:
        def __init__(self, gpu=None):
            self.gpu = gpu

        def with_options(self, gpu):
            return _Cls(gpu)

        def __call__(self):
            p = pools[self.gpu]
            p.run_batch = p
            return p
    dicts = {app.KBOX_GPU_WARM_DICT: {"TrustedGpu:H100!": {"window_s": 120, "applied_at": 1000.0},
                                      "TrustedGpu:L4": {"window_s": 60, "applied_at": 3000.0}},
             app.KBOX_GPU_DEPLOY[0]: {app.KBOX_GPU_DEPLOY[1]: {"state": "ready", "ready_at": 2000.0}}}
    monkeypatch.setattr(app.modal.Cls, "from_name", lambda a, c: _Cls())
    monkeypatch.setattr(app.modal.Dict, "from_name", lambda n, create_if_missing=False: dicts[n])
    monkeypatch.setattr(app, "_kbox_gpu_types", lambda: ["H100", "B200", "L4"])
    app.release_gpus()
    default = modal_sandbox.TRUSTED_GPU_SCALEDOWN
    assert pools["H100!"].windows == [{"scaledown_window": 2}, {"scaledown_window": default}]
    assert pools["B200"].windows == [{"scaledown_window": 2}, {"scaledown_window": default}]
    assert pools["L4"].windows == [{"scaledown_window": 2}, {"scaledown_window": 60}]


def test_a_window_saved_before_kernelboxs_deploy_is_not_put_back_later(kbox, monkeypatch):
    """The delayed restore (a release whose container stopped mid-drain) put back the
    window saved at the drain, even when KernelBox deployed in between and had reset the pool:
    an old 30 s one, or a long window it had dropped."""
    app, d, router = kbox
    key = app.RESTORE_PREFIX + "TrustedGpu:H100"
    app.state.put(key, {"gpu": "H100", "window_s": 30, "at": 1000.0})
    applied = []

    class _Cls:
        def __init__(self, gpu=None):
            self.gpu = gpu

        def with_options(self, gpu):
            return _Cls(gpu)

        def __call__(self):
            return types.SimpleNamespace(update_autoscaler=lambda **kw: applied.append(kw))
    monkeypatch.setattr(app.modal.Cls, "from_name", lambda a, c: _Cls())
    monkeypatch.setattr(app.modal.Dict, "from_name", lambda n, create_if_missing=False: {
        app.KBOX_GPU_DEPLOY[1]: {"state": "ready", "ready_at": 2000.0}})
    assert app.restore_gpu_windows() == [] and applied == []
    assert app.state.get(key) is None


def test_the_release_call_runs_in_the_background_and_all_stops_the_studio(kbox, monkeypatch):
    app, d, router = kbox
    monkeypatch.setattr(app, "release_gpus", lambda: [{"what": "GPUs", "result": "nothing running"}])
    monkeypatch.setattr(app.modal.Cls, "from_name", lambda a, c: (lambda: router))
    retired = []
    monkeypatch.setattr(app, "_stop_taking_requests", lambda: retired.append(1))
    with pytest.raises(ValueError):
        d.release({"what": "everything"})
    d.release({"what": "all"})
    import threading
    for t in threading.enumerate():
        if t.name == "studio-release":
            t.join(5)
    st = d.release_state
    assert st["done"] and [r["what"] for r in st["results"]] == ["router", "GPUs", "studio"]
    assert retired == [1] and d.retiring and app.RELEASING_KEY not in app.state.keys()
    assert router.windows == [{"min_containers": 0, "scaledown_window": 2}, {"min_containers": 0}]


@pytest.fixture()
def stopping(kbox, monkeypatch):
    """A studio that saves for real, and what its Volume holds each time it stops."""
    app, d, router = kbox
    stops = []
    monkeypatch.setattr(app, "release_gpus", lambda: [{"what": "GPUs", "result": "nothing running"}])
    monkeypatch.setattr(app.modal.Cls, "from_name", lambda a, c: (lambda: router))
    monkeypatch.setattr(app, "_stop_taking_requests", lambda: stops.append(saved(app)))
    monkeypatch.setattr(d, "RELEASE_POLL_S", 0)

    def release(**body):
        d.release(body)
        _join("studio-release")
        return d.release_state
    return app, d, router, stops, release


def _join(name):
    for t in threading.enumerate():
        if t.name == name:
            t.join(10)


def _new_kernel(app, name="k3.json"):
    with open(f"{app.STATE}/data/{name}", "w") as f:
        f.write("{}")


def _full_volume():
    raise RuntimeError("the Volume is full")


def test_a_stop_saves_the_newest_work_first(stopping):
    app, _d, _router, stops, release = stopping
    _new_kernel(app)
    assert "k3.json" not in saved(app)
    st = release(what="studio")
    assert st["done"] and "unsaved" not in st
    assert st["results"][-1]["result"].startswith("stopping: everything is saved.")
    assert len(stops) == 1 and "k3.json" in stops[0]


@pytest.mark.parametrize("last_save", ["works", "fails"])
def test_edits_made_during_the_save_before_a_stop_are_saved_too(stopping, monkeypatch, last_save):
    """The exit's save has little time, so the studio saves once more when its door takes no more edits."""
    app, d, router, stops, release = stopping
    sync, stopping_at = d.sync, []

    def typing(*args, **kwargs):
        if d.retiring:
            stopping_at.append(d.hooks().unavailable())
            with pytest.raises(ValueError, match="already running"):
                d.release({"what": "studio", "discard_unsaved": True})
            with pytest.raises(ValueError, match="a release is stopping the studio"):
                d.save({})
            if last_save == "fails":
                monkeypatch.setattr(app.data_vol, "commit", _full_volume)
            return sync(*args, **kwargs)
        rep = sync(*args, **kwargs)
        _new_kernel(app, "newer.json")
        return rep
    monkeypatch.setattr(d, "sync", typing)
    _new_kernel(app)
    st = release(what="studio")
    assert stopping_at and set(stopping_at) == {"it is stopping"} and st["done"]
    if last_save == "works":
        assert len(stops) == 1 and {"k3.json", "newer.json"} <= set(stops[0])
        assert st["results"][-1]["result"].startswith("stopping: everything is saved. The next request")
        assert router.windows == [{"min_containers": 0}]
    else:
        assert not stops and not d.retiring and d.hooks().unavailable() is None, "it takes edits again"
        assert "the Volume is full" in st["unsaved"]["why"] and [r["result"][:11] for r in st["results"]] == ["not stopped"]
        assert router.windows == [], "nothing lets Modal end a studio that stays up"


def test_a_job_that_began_during_the_save_before_a_stop_is_waited_for(stopping, monkeypatch):
    app, d, _router, stops, release = stopping
    d.procs["kscope"] = object()                     # the serve is up (only then is it asked)
    sync, began, answers = d.sync, [], []

    def jobs(*args, **kwargs):
        if not answers:
            return []
        if answers.pop(0) == "it ends":
            _new_kernel(app, "result.json")
        return [{"op": "ktime", "name": "llama"}]

    def saving(*args, **kwargs):
        if not began:
            began.append(1)
            answers.extend(["it runs", "it runs", "it ends"])
        return sync(*args, **kwargs)
    monkeypatch.setattr(app, "kscope_jobs", jobs)
    monkeypatch.setattr(d, "sync", saving)
    st = release(what="studio")
    assert not answers and len(stops) == 1 and "result.json" in stops[0]
    assert "after the jobs in flight finished" in st["results"][-1]["result"]


def test_a_stop_waits_for_the_edit_that_was_running_when_the_door_closed(stopping, monkeypatch):
    app, d, _router, stops, release = stopping
    sync, running = d.sync, []

    def ends():
        while not d.retiring:
            time.sleep(0.005)
        time.sleep(0.05)
        _new_kernel(app, "running.json")
        d.hooks().on_mutation_done()

    def saving(*args, **kwargs):
        if not running:
            d.hooks().on_mutation_start()
            running.append(threading.Thread(target=ends, daemon=True))
            running[0].start()
        return sync(*args, **kwargs)
    monkeypatch.setattr(d, "sync", saving)
    release(what="studio")
    assert len(stops) == 1 and "running.json" in stops[0]


def test_a_job_that_the_last_request_leaves_behind_is_waited_for(stopping, monkeypatch):
    """A run sent with wait_s goes on after its answer, and the serve lists it only once it has begun."""
    app, d, _router, stops, release = stopping
    d.procs["kscope"] = object()                     # the serve is up (only then is it asked)
    sync, request, left_behind, asked = d.sync, [], [], []

    def ends():
        while not d.retiring:
            time.sleep(0.005)
        time.sleep(0.05)
        left_behind.append(1)
        d.hooks().on_mutation_done()

    def saving(*args, **kwargs):
        if not request:
            d.hooks().on_mutation_start()
            request.append(threading.Thread(target=ends, daemon=True))
            request[0].start()
        return sync(*args, **kwargs)

    def jobs(*args, **kwargs):
        if not left_behind:
            return []
        asked.append(1)
        if len(asked) < 4:
            return [{"op": "ktime", "name": "llama"}]
        _new_kernel(app, "result.json")
        return []
    monkeypatch.setattr(d, "sync", saving)
    monkeypatch.setattr(app, "kscope_jobs", jobs)
    st = release(what="studio")
    assert len(stops) == 1 and "result.json" in stops[0]
    assert "after the jobs in flight finished" in st["results"][-1]["result"]


def test_a_release_that_fails_says_so_and_lets_a_later_one_start(stopping, monkeypatch):
    _app, d, _router, stops, release = stopping
    save_now, failed = d.save_now, []

    def fails_once():
        if d.retiring and not failed:
            failed.append(1)
            raise RuntimeError("can't start new thread")
        return save_now()
    monkeypatch.setattr(d, "save_now", fails_once)
    st = release(what="studio")
    assert st["done"] and not stops and d.hooks().unavailable() is None, "it takes requests again"
    assert st["results"] == [{"what": "studio", "result": "not stopped: RuntimeError: can't start new thread"}]
    with monkeypatch.context() as patch:
        patch.setattr(threading.Thread, "start", lambda self: (_ for _ in ()).throw(RuntimeError("can't start new thread")))
        with pytest.raises(RuntimeError):
            d.release({"what": "studio"})
    release(what="studio")
    assert len(stops) == 1


def test_work_made_while_the_router_stops_is_saved_before_the_studio_stops(stopping, monkeypatch):
    app, _d, _router, stops, release = stopping
    monkeypatch.setattr(app, "release_gpus", lambda: _new_kernel(app) or [])
    st = release(what="all")
    assert [r["what"] for r in st["results"]] == ["router", "studio"]
    assert len(stops) == 1 and "k3.json" in stops[0]


def test_a_job_that_began_while_the_router_stopped_is_waited_for(stopping, monkeypatch):
    app, d, _router, stops, release = stopping
    d.procs["kscope"] = object()                     # the serve is up (only then is it asked)
    began, asked = [], []

    def jobs(*a, **k):
        if not began:
            return []
        asked.append(len(stops))
        return [{"op": "ktime", "name": "llama"}] if len(asked) < 3 else []
    monkeypatch.setattr(app, "kscope_jobs", jobs)
    monkeypatch.setattr(app, "release_gpus", lambda: began.append(1) or [])
    release(what="all")
    assert asked[:3] == [0, 0, 0] and len(stops) == 1


def test_a_discard_does_not_wait_for_a_serve_that_cannot_say_whether_a_job_runs(stopping, monkeypatch):
    app, d, _router, stops, release = stopping
    d.procs["kscope"] = object()

    def dead(*a, **k):
        raise OSError("connection refused")
    monkeypatch.setattr(app, "kscope_jobs", dead)
    release(what="studio", discard_unsaved=True)
    assert len(stops) == 1


def test_a_released_studio_takes_no_more_requests(stopping):
    _app, d, _router, stops, release = stopping
    assert d.hooks().unavailable() is None
    release(what="studio")
    assert len(stops) == 1 and "stopping" in d.hooks().unavailable()
    d.settings = dict(d.settings, nonpreemptible=True)
    assert d.hooks().unavailable() is None, "after a switch the door sends people to the other web function"


def test_a_switch_of_the_web_function_refuses_while_work_is_unsaved(stopping, monkeypatch):
    app, d, _router, _stops, _release = stopping
    monkeypatch.setattr(app.data_vol, "commit", _full_volume)
    _new_kernel(app)
    rev = d.status()["settings_rev"]
    with pytest.raises(ValueError, match="^not switched: .*the Volume is full"):
        d.update_settings({"nonpreemptible": True, "if_rev": rev})
    assert d.settings["nonpreemptible"] is False and d.status()["settings_rev"] == rev
    d.update_settings({"nonpreemptible": False, "warm_minutes": 15, "if_rev": rev})
    assert d.settings["warm_minutes"] == 15, "a form that sends the same value is no switch"
    d.update_settings({"nonpreemptible": True, "discard_unsaved": True, "if_rev": d.status()["settings_rev"]})
    assert d.settings["nonpreemptible"] is True and "discard_unsaved" not in d.settings


def test_a_switch_with_saving_off_is_refused_until_the_owner_discards_the_work(stopping):
    """Also by a form that turns saving on, because that save has not run yet."""
    app, d, _router, _stops, _release = stopping
    d.update_settings({"persist_mode": "off", "if_rev": d.status()["settings_rev"]})
    _new_kernel(app)
    for more in ({}, {"persist_mode": "essentials"}):
        with pytest.raises(ValueError, match="^not switched: saving is off"):
            d.update_settings({"nonpreemptible": True, **more, "if_rev": d.status()["settings_rev"]})
    d.update_settings({"nonpreemptible": True, "discard_unsaved": True, "if_rev": d.status()["settings_rev"]})
    assert d.settings["nonpreemptible"] is True


def test_a_discarded_switch_is_not_called_failed_when_its_save_fails(stopping, monkeypatch):
    """The console sends the save mode with every change, and the switch holds by then."""
    _app, d, _router, _stops, _release = stopping
    rev = d.status()["settings_rev"]
    monkeypatch.setattr(d, "sync", lambda *a, **k: (_ for _ in ()).throw(d.persist._items().ItemError("x", "changed")))
    got = d.update_settings({"nonpreemptible": True, "persist_mode": "full", "discard_unsaved": True, "if_rev": rev})
    assert got["settings"]["nonpreemptible"] is True and got["settings"]["persist_mode"] == "full"


def test_a_passive_container_takes_a_switch_back_only_with_a_discard(stopping):
    """The other web function may be unable to start, and then nobody else can."""
    _app, d, _router, _stops, _release = stopping
    d.passive = True
    body = {"nonpreemptible": True, "if_rev": d.status()["settings_rev"]}
    with pytest.raises(ValueError, match="only the active web function"):
        d.update_settings(dict(body))
    assert d.update_settings({**body, "discard_unsaved": True})["settings"]["nonpreemptible"] is True


def test_a_switch_that_also_saves_less_is_refused(stopping):
    """Its save would run under the old settings and could not name what the new ones leave out."""
    _app, d, _router, _stops, _release = stopping
    d.update_settings({"persist_mode": "full", "if_rev": d.status()["settings_rev"]})
    for less in ({"persist_cap_mb": 16}, {"persist_mode": "essentials"}, {"persist_mode": "off"}):
        with pytest.raises(ValueError, match="^not switched: the same change also saves less"):
            d.update_settings({"nonpreemptible": True, **less, "if_rev": d.status()["settings_rev"]})
        assert d.settings["persist_mode"] == "full" and d.settings["persist_cap_mb"] > 16
    more = {"persist_mode": "full", "persist_cap_mb": d.settings["persist_cap_mb"] + 1}
    d.update_settings({"nonpreemptible": True, **more, "if_rev": d.status()["settings_rev"]})
    assert d.settings["nonpreemptible"] is True


def test_a_save_names_only_what_is_left_out(stopping):
    app, d, _router, _stops, _release = stopping
    d.settings = dict(d.settings, persist_cap_mb=16)
    os.makedirs(f"{app.STATE}/work/k", exist_ok=True)
    with open(f"{app.STATE}/work/k/k.cu", "wb") as f:
        f.write(b"x" * (14 << 20))
    assert d.save_now() == {"state": "saved", "line": "everything is saved"}
    assert "% of the 16 MiB cap" in d.last_sync["warning"], "which is no loss"
    d.settings = dict(d.settings, persist_mode="full")
    assert d.persist.classify("work/k/run.h5") == "history"
    with open(f"{app.STATE}/work/k/run.h5", "wb") as f:
        f.write(b"x" * (3 << 20))
    got = d.save_now()
    assert got["state"] == "saved" and got["warning"].startswith("1 older run history file(s) are left out")


def test_a_copy_that_its_check_refused_is_not_called_saved(stopping, monkeypatch):
    app, d, _router, _stops, _release = stopping
    _new_kernel(app)
    check, checks = d.persist._check_promoted, []

    def refused_twice(vol):                     # by the save that made it, and when the next one looks again
        checks.append(1)
        if len(checks) <= 2:
            raise d.persist._items().ItemError("snapshot_payload", "k3.json is cut off")
        check(vol)
    monkeypatch.setattr(d.persist, "_check_promoted", refused_twice)
    turns, sync = [], d.sync
    monkeypatch.setattr(d, "sync", lambda *a, **k: turns.append(sync(*a, **k)) or turns[-1])
    assert d.save_now()["state"] == "saved"
    assert "not whole" in turns[0]["commit_error"] and len(turns) == 2 and turns[1]["changed"]


def test_a_stop_names_what_the_saved_copy_leaves_out(stopping, monkeypatch):
    app, d, _router, _stops, _release = stopping
    os.makedirs(f"{app.STATE}/work/.climb/gemm")
    got = d.save_now()
    assert got["state"] == "saved" and got["warning"] == "The journals of kernelbox climb searches aren't kept after a stop."
    assert got["line"].endswith(got["warning"])


def test_a_deletion_that_goes_on_by_itself_is_not_called_undone(dep, monkeypatch):
    app, d = dep
    rename = os.rename
    monkeypatch.setattr(d.persist.os, "rename", lambda *a, **k: (_ for _ in ()).throw(OSError("the mount went away")))
    with pytest.raises(ValueError, match="the deletion has begun and saving is off, .*the mount went away"):
        delete(d)
    monkeypatch.setattr(d.persist.os, "rename", rename)
    d.sync()
    assert saved(app) == [] and not d.persist.deletion_open(f"{app.VOL}/kscope-items-v2")


@pytest.mark.parametrize("what", ["studio", "all"])
def test_a_stop_whose_save_fails_keeps_the_studio_and_says_why_and_how_much(stopping, monkeypatch, what):
    app, d, router, stops, release = stopping
    monkeypatch.setattr(app.data_vol, "commit", _full_volume)
    _new_kernel(app)
    st = release(what=what)
    assert st["done"] and not stops and not d.retiring and router.windows == [], "the router stays up too"
    left = st["unsaved"]
    assert "the Volume is full" in left["why"] and left["files"] >= 1 and left["bytes"] > 0
    assert st["results"] == [{"what": "studio", "result": "not stopped: " + left["line"]}]
    assert "not saved: the Volume commit failed" in left["line"]
    assert d.status()["release"]["unsaved"] == left, "the console reads it here"
    # only the owner's own word stops it all the same
    with pytest.raises(ValueError, match="discard_unsaved is true or false"):
        d.release({"what": what, "discard_unsaved": "yes"})
    st = release(what=what, discard_unsaved=True)
    assert len(stops) == 1 and d.retiring
    assert "what isn't saved is lost, as asked" in st["results"][-1]["result"]


def test_a_stop_with_saving_off_names_it_and_stops(stopping):
    app, d, _router, stops, release = stopping
    d.update_settings({"persist_mode": "off", "if_rev": d.status()["settings_rev"]})
    _new_kernel(app)
    st = release(what="studio")
    assert len(stops) == 1 and "k3.json" not in stops[0] and "unsaved" not in st
    assert "saving is off" in st["results"][-1]["result"]


def test_a_save_that_never_ends_counts_as_unsaved(dep, monkeypatch):
    _app, d = dep
    gate = threading.Event()

    def hangs(final=False):
        gate.wait(20)
        return {}
    monkeypatch.setattr(d, "sync", hangs)
    monkeypatch.setattr(d, "STALLED_AFTER_S", 0.05)
    try:
        got = d.save_now()
        assert got["state"] == "unsaved" and "has not finished" in got["line"] and got["files"] is None
        assert got["line"].startswith("the latest changes are not saved")
    finally:
        gate.set()
        _join("studio-save-now")


def test_somebody_who_goes_on_editing_does_not_hold_a_stop_up(dep, monkeypatch):
    """What was there at the call is saved. The exit saves the newer edits, like the ones made after the answer."""
    app, d = dep
    monkeypatch.setattr(d, "RELEASE_POLL_S", 0)
    sync, data = d.sync, f"{app.STATE}/data"

    def typing(*args, **kwargs):
        rep = sync(*args, **kwargs)
        with open(f"{data}/newer.json", "w") as f:
            f.write("newer")
        return rep
    with open(f"{data}/there.json", "w") as f:
        f.write("there")
    with monkeypatch.context() as patch:
        patch.setattr(d, "sync", typing)
        got = d.save_now()
    assert got == {"state": "saved", "line": "everything is saved. 1 file (5 bytes) is newer, and the next save takes that"}
    assert "there.json" in saved(app) and "newer.json" not in saved(app)


def test_a_save_from_before_the_question_answers_nothing(dep, monkeypatch):
    """Another save holds the lock the whole time, and the last good one is older than the work."""
    app, d = dep
    d.sync()
    monkeypatch.setattr(d, "RELEASE_POLL_S", 0)
    monkeypatch.setattr(d, "SYNC_LOCK_WAIT_S", 0.01)
    _new_kernel(app)
    with d.sync_lock:
        got = d.save_now()
    assert got["state"] == "unsaved" and "another save still holds the save" in got["why"]
    with monkeypatch.context() as patch:              # one that began after it did well, but says nothing of what it left out
        patch.setattr(d, "sync", lambda: setattr(d, "_last_good_at", time.time()) or {"refused": "busy", "changed": False})
        assert d.save_now()["state"] == "unsaved"
    assert d.save_now()["state"] == "saved" and "k3.json" in saved(app)


def test_a_save_that_never_gets_past_the_newer_edits_leaves_work_unsaved(dep, monkeypatch):
    _app, d = dep
    monkeypatch.setattr(d, "RELEASE_POLL_S", 0)
    monkeypatch.setattr(d, "_pending_paths", lambda s=None: {d.persist.ACTIVE_CALL_LOG: 90})
    assert d.save_now() == {"state": "saved", "line": "everything is saved"}, "a line in the call log is no edit"
    monkeypatch.setattr(d, "_pending_paths", lambda s=None: {"data/k1.json": 5})
    monkeypatch.setattr(d, "sync", lambda: d._not_good("a newer edit", 1.0, overtaken=True) or {"failed": 1, "changed": False})
    got = d.save_now()
    assert got["state"] == "unsaved" and got["overtaken"]
    assert got["line"] == "1 file (5 bytes) is not saved: the workspace kept changing while it was saved"


def test_the_save_call_saves_and_names_the_jobs_that_still_run(dep, monkeypatch):
    app, d = dep
    d.procs["kscope"] = object()                     # the serve is up (only then is it asked)
    monkeypatch.setattr(app, "kscope_jobs", lambda *a, **k: [{"op": "ktime", "name": "llama"}])
    _new_kernel(app)
    out = d.hooks().save({})
    assert out["save"]["state"] == "saved" and "k3.json" in saved(app)
    assert out["jobs"]["in_flight"] == 1 and out["jobs"]["rows"] == [{"op": "ktime", "name": "llama"}]
    with pytest.raises(ValueError, match="takes no fields"):
        d.save({"force": True})
    d.passive = True
    with pytest.raises(ValueError, match="active web function"):
        d.save({})


def test_a_busy_kernelbox_keeps_its_router(kbox, monkeypatch):
    app, d, router = kbox
    monkeypatch.setattr(app, "kbox_busy", lambda: {"gpu_running": 1, "gpu_waiting": 2, "campaigns": 0})
    out = app.release_router(dict(app.DEFAULTS))
    assert out["result"].startswith("kept: KernelBox is busy (1 gpu running, 2 gpu waiting)")
    assert router.windows == []

    def down():
        raise OSError("no route")
    monkeypatch.setattr(app, "kbox_busy", down)
    assert app.release_router(dict(app.DEFAULTS))["result"].startswith("kept: could not ask")
    assert router.windows == []


def test_a_gpu_window_left_short_is_put_back_by_the_guard(kbox, monkeypatch):
    app, d, router = kbox
    pool = _Pool(0)

    class _Cls:
        def with_options(self, gpu):
            return self

        def __call__(self):
            return pool
    monkeypatch.setattr(app.modal.Cls, "from_name", lambda a, c: _Cls())
    monkeypatch.setattr(app, "apply_kbox_router", lambda s: {"managed": True})
    app.state.put("last_activity", app.time.time())          # not idle: the studio's own part stays
    key = app.RESTORE_PREFIX + "TrustedGpu:H100"
    app.state.put(key, {"gpu": "H100", "window_s": 120, "at": app.time.time() - 10})
    assert "gpu_windows_restored" not in app.guard_body() and pool.windows == []   # too recent
    app.state.put(key, {"gpu": "H100", "window_s": 120, "at": app.time.time() - 600})
    app.state.put(app.RELEASING_KEY, app.time.time() + 100)
    out = app.guard_body()
    assert out["kbox_router"] == {"deferred": "a release is running"} and pool.windows == []
    app.state.pop(app.RELEASING_KEY)
    out = app.guard_body()
    assert out["gpu_windows_restored"] == ["H100"] and pool.windows == [{"scaledown_window": 120}]
    assert key not in app.state.keys()


def test_no_router_reapply_during_a_release(kbox, monkeypatch):
    app, d, router = kbox
    calls = []
    monkeypatch.setattr(app, "apply_kbox_router", lambda s: calls.append(1) or {"managed": True})
    d.release_state = {"what": "router", "done": False, "results": []}
    assert d.apply_to_modal(idle_s=0.0)["kbox_router"] == {"deferred": "a release is running"}
    assert d._applied_rev != d.settings_rev            # the loop applies it again afterwards
    d.release_state["done"] = True
    d.apply_to_modal(idle_s=0.0)
    assert calls == [1] and d._applied_rev == d.settings_rev


def test_kbox_busy_reads_both_queue_shapes_and_every_live_campaign(dep, monkeypatch):
    app, d = dep
    answers = {"compileiq_capabilities": {"available": True}}

    def tool(name, args):
        if isinstance(answers[name], Exception):
            raise answers[name]
        return answers[name]
    monkeypatch.setattr(app, "_kbox_tool", tool)
    answers["server_status"] = {"gpu_queue": {"active": {"a": 1, "b": 2}, "waiting": 1},  # admin: raw
                                "your_tier": "admin"}     # an older KernelBox: its list is everyone's
    answers["compileiq_list"] = {"campaigns": [{"status": "searching"}, {"status": "validating"},
                                               {"status": "completed"}, {"status": "queued"}]}
    assert app.kbox_busy() == {"gpu_running": 3, "gpu_waiting": 1, "campaigns": 3}
    answers["server_status"] = {"gpu_queue": {"active_count": 0, "waiting": 0},           # public
                                "your_tier": "admin"}
    answers["compileiq_list"] = {"campaigns": [{"status": "interrupted"}]}
    assert app.kbox_busy() == {"gpu_running": 0, "gpu_waiting": 0, "campaigns": 0}
    answers["compileiq_list"] = TimeoutError("slow")              # on, but no answer: not "none"
    with pytest.raises(TimeoutError):
        app.kbox_busy()
    answers["compileiq_capabilities"] = {"available": False}       # off: no campaigns to lose
    assert app.kbox_busy()["campaigns"] == 0


def test_kbox_busy_sees_every_tokens_campaigns_from_a_standard_studio_token(dep, monkeypatch):
    """The studio's token is a standard one, and compileiq_list shows a standard token only its own campaigns.
    Another token's campaign between two GPU trials would then read as idle, and release_router would scale
    KernelBox's router down under it. So KernelBox counts every caller's open campaigns, and an older
    KernelBox's partial list counts as unknown activity."""
    app, d = dep
    answers = {"server_status": {"gpu_queue": {"active_count": 0, "waiting": 0}, "your_tier": "standard"},
               "compileiq_capabilities": {"available": True, "open_campaigns": 2},
               "compileiq_list": {"campaigns": []}}                # the studio token's own: none
    monkeypatch.setattr(app, "_kbox_tool", lambda name, args: answers[name])
    assert app.kbox_busy()["campaigns"] == 2
    del answers["compileiq_capabilities"]["open_campaigns"]         # an older KernelBox
    with pytest.raises(RuntimeError, match="only its own"):
        app.kbox_busy()


def test_an_idle_router_is_not_woken_to_ask(kbox, monkeypatch):
    app, d, router = kbox
    router.runners = 0
    asked = []
    monkeypatch.setattr(app, "kbox_busy", lambda: asked.append(1) or {})
    assert app.release_router(dict(app.DEFAULTS))["result"] == "nothing running" and asked == []


def _expire(app):
    for k in list(app.state.keys()):
        app.state.pop(k)


def test_a_week_away_does_not_turn_saving_back_on(dep):
    app, d = dep
    delete(d)
    assert d.current_settings()["persist_mode"] == "off"
    _expire(app)
    d2 = app.Deployment("Web", False)
    d2.holds_lease = lambda: True
    d2.refresh_settings()
    assert d2.current_settings()["persist_mode"] == "essentials", "the Dict forgot them"
    assert d2.recover_settings()
    assert d2.current_settings()["persist_mode"] == "off" and d2.settings_rev == 1
    assert app.load_settings()["persist_mode"] == "off", "written back to the Dict"
    assert not d2.recover_settings(), "only when the Dict has none"


def test_every_settings_change_reaches_the_volume_copy(dep):
    app, d = dep
    d.update_settings({"persist_mode": "full", "warm_minutes": 30, "if_rev": d.status()["settings_rev"]})
    d.sync()
    _expire(app)
    d2 = app.Deployment("Web", False)
    d2.refresh_settings()
    assert d2.recover_settings()
    s = d2.current_settings()
    assert s["persist_mode"] == "full" and s["warm_minutes"] == 30, "full keeps its run history"


@pytest.mark.parametrize("what", ["the Volume", "the settings copy", "the Dict"])
def test_a_start_that_cannot_read_the_settings_never_saves_on_the_defaults(dep, monkeypatch, what):
    """After a week away only the Volume's copy has them. One failed read is tried again, and a lasting one ends the start."""
    app, d = dep
    d.update_settings({"persist_mode": "full", "if_rev": d.status()["settings_rev"]})
    d.sync()
    _expire(app)
    fails = []

    def failing(real, matters=lambda *a: True):
        def call(*args, **kwargs):
            if fails and matters(*args):
                raise fails.pop()
            return real(*args, **kwargs)
        return call
    if what == "the Volume":
        monkeypatch.setattr(app.data_vol, "reload", failing(lambda: None), raising=False)
    elif what == "the Dict":
        monkeypatch.setattr(app, "_settings_store", failing(app._settings_store))
    else:
        monkeypatch.setattr("builtins.open", failing(open, lambda path, *a: path == d._settings_copy_path()))
    monkeypatch.setattr("_app_control.time", Clock(sleep=lambda s: None))
    fails[:] = [OSError(5, "Input/output error")] * 3
    with pytest.raises(OSError):
        app.Deployment("Web", False).read_settings()
    fails[:] = [OSError(5, "Input/output error")]
    d2 = app.Deployment("Web", False)
    d2.read_settings()
    assert d2.current_settings()["persist_mode"] == "full" and not fails


def test_a_start_whose_second_read_fails_never_takes_the_defaults(dep, monkeypatch):
    """A start that found no settings, or saw others land while it read the Volume's copy, reads the Dict again. That
    read swallows its error."""
    app, d = dep
    real, fails = app.load_settings_rev, [ConnectionError("no answer")] * 3

    def load():
        if fails:
            raise fails.pop()
        return real()
    monkeypatch.setattr(app, "load_settings_rev", load)
    monkeypatch.setattr("_app_control.time", Clock(sleep=lambda s: None))
    _expire(app)
    os.remove(d._settings_copy_path())
    with pytest.raises(RuntimeError, match="does not answer"):
        app.Deployment("Web", False).read_settings()
    _copy_on_volume(app, d, warm_minutes=42)
    monkeypatch.setattr(app.data_vol, "reload", lambda: app.write_settings(
        lambda cur, n: dict(cur, persist_mode="full")), raising=False)
    fails[:] = [ConnectionError("no answer")]
    d2 = app.Deployment("Web", False)
    d2.read_settings()
    assert d2.settings["persist_mode"] == "full" and d2.settings_rev == 1 and not fails


def test_a_change_from_the_other_container_is_copied_on_the_next_sync(dep):
    app, d = dep
    d.sync()
    app.write_settings(lambda cur, n: dict(cur, warm_minutes=42))
    d.dirty.clear()
    d.refresh_settings()
    assert d.dirty.is_set(), "a newer revision marks the copy stale"
    assert d.sync()["changed"]
    import json as _j
    with open(d._settings_copy_path()) as f:
        assert _j.load(f)["settings"]["warm_minutes"] == 42


def test_a_recovery_keeps_what_validates_and_marks_only_the_volumes_copy(dep):
    app, d = dep
    import json as _j
    os.makedirs(os.path.dirname(d._settings_copy_path()), exist_ok=True)
    with open(d._settings_copy_path(), "w") as f:      # a value a later release refuses
        _j.dump({"settings": {"warm_minutes": 9999, "persist_mode": "off", "junk": 1}}, f)
    _expire(app)
    d2 = app.Deployment("Web", False)
    assert d2.recover_settings()
    assert d2.current_settings()["persist_mode"] == "off" and d2.current_settings()["warm_minutes"] == app.DEFAULTS["warm_minutes"]
    _expire(app)
    app.write_settings(lambda cur, n: dict(cur, warm_minutes=43))
    d3 = app.Deployment("Web", False)
    d3.holds_lease = lambda: True
    assert not d3.recover_settings()
    with open(d._settings_copy_path(), "w") as f:
        _j.dump({"settings": {"warm_minutes": 5}}, f)
    for k in list(app.state.keys()):
        if k != "settings:1":
            app.state.pop(k)
    d3.refresh_settings()
    d3._settings_copied = {"warm_minutes": 5}
    assert d3.sync()["changed"] and d3._settings_copied["warm_minutes"] == 43


@pytest.mark.parametrize("passive", [False, True])
def test_start_returns_at_the_door_and_applies_the_autoscaler_after_it(dep, monkeypatch, passive):
    import threading
    import time
    app, d = dep
    import frontdoor
    if passive:
        d.np = True                                     # the settings say Web is the active one
    order, gate = [], threading.Event()
    monkeypatch.setattr(frontdoor, "make_server", lambda *a, **k: object())
    monkeypatch.setattr(frontdoor, "serve_in_thread", lambda srv: order.append("door"))
    for name in ("watch_kbox_url_if_pending", "_ensure_viewer", "recover_settings", "acquire_lease",
                 "heartbeat", "restore", "seed_examples", "start_serves", "loop", "offer_tutorials"):
        monkeypatch.setattr(d, name, lambda *a, _n=name, **k: order.append(_n))
    d.actor_key = b"k" * 32                            # start_serves' (faked here)
    real_refresh = d.refresh_settings

    def refresh():
        order.append("refresh")
        if "door" in order:                   # the re-read after the door waits too
            assert gate.wait(10)
        real_refresh()
    monkeypatch.setattr(d, "refresh_settings", refresh)

    def apply(s, idle_s=0.0, **k):
        order.append("apply")
        assert gate.wait(10)
        return {"set": 1}
    monkeypatch.setattr(app, "apply_autoscaler", apply)
    returned = threading.Event()
    t = threading.Thread(target=lambda: (d.start(), returned.set()), daemon=True)
    t.start()
    assert returned.wait(5), f"start() waited for the autoscaler's apply: {order}"
    assert "door" in order and order.index("refresh") < order.index("door"), order
    assert "after_door_s" not in d.boot, "the apply ran before start returned"
    gate.set()
    for _ in range(100):
        if "after_door_s" in d.boot:
            break
        time.sleep(0.05)
    assert "after_door_s" in d.boot and order.index("door") < len(order) - 1 - order[::-1].index("apply")
    assert d.passive == passive
    if not passive:
        assert order.count("refresh") == 2, "the settings are read again after the door, as before"
        assert d._applied_rev == d.settings_rev


def test_a_failing_apply_after_the_door_is_printed_not_raised(dep, monkeypatch, capsys):
    import time
    app, d = dep

    def fail(s, idle_s=0.0, **k):
        raise RuntimeError("Modal API down")
    monkeypatch.setattr(app, "apply_autoscaler", fail)
    d.after_door()
    assert "[studio] autoscaler: Modal API down" in capsys.readouterr().out
    assert "after_door_s" in d.boot and d._applied_rev is None


def test_a_long_start_reads_the_settings_again_before_the_door(dep, monkeypatch):
    app, d = dep
    import frontdoor
    order = []
    monkeypatch.setattr(frontdoor, "make_server", lambda *a, **k: object())
    monkeypatch.setattr(frontdoor, "serve_in_thread", lambda srv: order.append("door"))
    for name in ("watch_kbox_url_if_pending", "_ensure_viewer", "recover_settings", "acquire_lease",
                 "heartbeat", "restore", "seed_examples", "start_serves", "loop", "offer_tutorials"):
        monkeypatch.setattr(d, name, lambda *a, _n=name, **k: order.append(_n))
    d.actor_key = b"k" * 32
    real_refresh = d.refresh_settings
    monkeypatch.setattr(d, "refresh_settings", lambda: order.append("refresh") or real_refresh())
    import threading
    started = threading.Event()
    monkeypatch.setattr(d, "after_door", lambda *a, **k: (order.append("after_door"), started.set()))
    d.start()
    assert started.wait(5) and order.index("door") < order.index("after_door")
    assert order[:order.index("door")].count("refresh") == 1, "a quick start: one read"
    order.clear()
    d.FRESH_AT_DOOR_S = -1.0                              # this start took "long"
    d.start()
    assert order[:order.index("door")].count("refresh") == 2, order


def test_a_release_waits_for_the_apply_after_the_door(dep, monkeypatch):
    import threading
    app, d = dep
    drained, gate = threading.Event(), threading.Event()
    monkeypatch.setattr(app, "release_router", lambda s, restore=True: drained.set() or {"what": "router"})

    def apply(s, idle_s=0.0, **k):
        assert gate.wait(10)
        return {"set": 1}
    monkeypatch.setattr(app, "apply_autoscaler", apply)
    d._after_door_done.clear()                       # as start() does before after_door
    threading.Thread(target=d.after_door, daemon=True).start()
    d.release({"what": "router"})
    assert not drained.wait(0.5), "the release drained the router before the startup apply"
    gate.set()
    assert drained.wait(10) and d._after_door_done.is_set()


def test_a_saved_copy_over_its_cap_warns_in_status_and_in_the_notes_for_mcp(dep, tmp_path, monkeypatch):
    app, d = dep
    notes = tmp_path / "notes.json"
    monkeypatch.setattr(app, "NOTES_FILE", str(notes))
    d.settings = dict(d.settings, persist_cap_mb=16)
    with open(f"{app.STATE}/data/big.json", "wb") as f:
        f.truncate(20 << 20)                                    # 20 MiB of essentials, 16 MiB cap
    rep = d.sync()
    assert rep["changed"] and not rep["refused"] and "over the" in rep["warning"]
    assert os.path.exists(f"{app.VOL}/kscope-items-v2/data/big.json")     # saved, not refused
    st = d.status()["volume"]
    assert "over the 16 MiB cap" in st["warning"]
    got = json.loads(notes.read_text())
    assert got["warnings"] == [st["warning"]] and got["restart"]["at"] == d.boot["t0"]


def test_sweeps_left_out_of_the_saved_copy_are_told_in_status_and_in_the_notes(dep, tmp_path, monkeypatch):
    """The notes are what KernelScope's page and its agents read (serve/deployment_notes.py)."""
    app, d = dep
    notes = tmp_path / "notes.json"
    monkeypatch.setattr(app, "NOTES_FILE", str(notes))
    monkeypatch.setattr(d.persist, "SWEEPS_CAP_MB", 1)
    d.settings = dict(d.settings, persist_mode="essentials")
    folder = f"{app.STATE}/work/k1/sweeps"
    os.makedirs(folder)
    for n in range(3):
        with open(f"{folder}/sw_{n:016x}.json", "wb") as f:
            f.truncate(512 << 10)
        os.utime(f.name, (1000 + n, 1000 + n))
    rep = d.sync()
    assert rep["changed"] and not rep["refused"]
    warning = d.status()["volume"]["warning"]
    assert warning.startswith("The saved copy leaves out 1 of 3 stored sweeps (0.5 MiB)")
    assert json.loads(notes.read_text())["warnings"] == [warning]
    with open(f"{app.VOL}/kscope-items-v2/{d.persist.MANIFEST}") as f:
        kept = {rel for rel in json.load(f)["files"] if rel.startswith("work/k1/sweeps/")}
    assert kept == {f"work/k1/sweeps/sw_{n:016x}.json" for n in (1, 2)}


def test_a_restore_stamps_the_age_of_the_state_it_brought_back(dep, tmp_path, monkeypatch):
    app, d = dep
    notes = tmp_path / "notes.json"
    monkeypatch.setattr(app, "NOTES_FILE", str(notes))
    d.restore()
    got = json.loads(notes.read_text())["restart"]
    assert got["restored_files"] >= 2 and abs(got["saved_copy_newest"] - os.path.getmtime(
        f"{app.VOL}/kscope-items-v2/data/k1.json")) < 5
    assert d.serve_env()["KSCOPE_DEPLOYMENT_NOTES_FILE"] == str(notes)


def test_a_stuck_lease_heartbeat_reaches_the_warning_surfaces(dep, tmp_path, monkeypatch):
    app, d = dep
    notes = tmp_path / "notes.json"
    monkeypatch.setattr(app, "NOTES_FILE", str(notes))
    d.write_notes()
    assert json.loads(notes.read_text())["warnings"] == []
    d.holds_lease = lambda: False
    for _ in range(app.Deployment.LATE_SYNCS_WARN - 1):
        assert d.sync()["refused"] == "the lease heartbeat is late; retrying"
    assert json.loads(notes.read_text())["warnings"] == []          # one or two late beats: noise
    d.sync()
    warn = json.loads(notes.read_text())["warnings"]
    assert warn and "saving is stopped" in warn[0] and "heartbeat" in warn[0]
    assert d.status()["volume"]["warning"] == warn[0]
    d.holds_lease = lambda: True
    assert not d.sync().get("refused")
    assert json.loads(notes.read_text())["warnings"] == []          # a sync landed: cleared


def test_a_start_stamps_its_container_clock(dep, monkeypatch):
    app, d = dep
    import frontdoor
    import time
    monkeypatch.setattr(frontdoor, "make_server", lambda *a, **k: object())
    monkeypatch.setattr(frontdoor, "serve_in_thread", lambda srv: None)
    for name in ("watch_kbox_url_if_pending", "_ensure_viewer", "recover_settings", "acquire_lease",
                 "heartbeat", "restore", "seed_examples", "start_serves", "loop", "offer_tutorials",
                 "after_door"):
        monkeypatch.setattr(d, name, lambda *a, **k: None)
    monkeypatch.setattr(app, "_proc_start_unix", lambda pid="1", **k: 1234.5 if pid == "1" else None)
    d.actor_key = b"k" * 32
    t = time.time()
    d.start()
    c = d.boot["clock"]
    assert c["container_start"] == 1234.5 and c["image_ready"] == app._IMAGE_READY_AT
    assert t <= c["app_ready"] <= time.time()


def test_the_studio_reads_process_start_as_kernelbox_does(tmp_path):
    import ast
    from pathlib import Path
    studio = Path(__file__).resolve().parents[2] / "studio"

    def taken_from(source, name):            # by itself, because KernelBox's module prepares its images at import
        text = (studio / source).read_text()
        node = next(n for n in ast.parse(text).body if isinstance(n, ast.FunctionDef) and n.name == name)
        names: dict = {"os": os}
        exec(ast.get_source_segment(text, node), names)
        return names[name]
    ours = taken_from("cloud/app.py", "_proc_start_unix")
    theirs = taken_from("kernelbox/python/kernelbox/mcp/modal.py", "proc_start_unix")
    (tmp_path / "proc" / "1").mkdir(parents=True)
    (tmp_path / "proc" / "stat").write_text("cpu 1\nbtime 1700000000\n")
    fields = ["S"] + ["0"] * 18 + ["2500"] + ["0"] * 10
    (tmp_path / "proc" / "1" / "stat").write_text("1 (a b)) " + " ".join(fields) + "\n")
    for pid in ("1", "2"):
        assert ours(pid, root=str(tmp_path), ticks=100) == theirs(pid, root=str(tmp_path), ticks=100)
    assert ours("1", root=str(tmp_path), ticks=100) == 1700000025.0
