"""Background control loop, job hold, settings, release, status, and lifecycle mixin for app.Deployment."""
from __future__ import annotations

import json
import math
import os
import secrets
import subprocess
import sys
import threading
import time


def _app():
    return sys.modules["app"]


def other_web_host(host: str, np: bool, labels: tuple) -> "str | None":
    """The other web function's address for a request that reached ``host``: the preemptible one's
    from the nonpreemptible one (``np``), and the other way round. ``labels`` are the two functions'
    address labels (app.WEB_LABEL, app.WEB_NP_LABEL), suffixed or not, and either address may be
    Modal's shortened form (rsi_core.deploy_guard.modal_host) or in a region, which the other keeps. A
    workspace-and-environment part too long to read from a shortened host is the one the deploy found
    (app.WEB_SOURCE_ENV), taken only where it gives ``host`` exactly. None when ``host`` is not this
    function's own Modal address (a custom domain, a proxy), or its part is neither readable nor known."""
    from rsi_core import deploy_guard          # not at import: an image build step has no rsi_core
    web, web_np = labels
    mine, theirs = (web_np, web) if np else (web, web_np)
    host = host.split(":", 1)[0]
    source = deploy_guard.modal_source(host, mine, os.environ.get("KG_STUDIO_WEB_SOURCE", ""))
    if source is None:
        return None
    return "https://" + deploy_guard.modal_host(source, theirs, deploy_guard.modal_host_parts(host)[1])


def placement(routing_region: str) -> dict:
    """Where this container runs, as Modal tells it (MODAL_REGION, MODAL_CLOUD_PROVIDER), beside the region where
    Modal takes in its requests. When the two differ, every request travels on from one to the other and back: a
    studio deployed with no region landed in eu-west and answered each request from Europe in 200 ms, where one
    in us-east took 120 to 147 ms (docs/perf/EDIT_LOOP.md section 16)."""
    region = os.environ.get("MODAL_REGION") or None
    cloud = os.environ.get("MODAL_CLOUD_PROVIDER", "").removeprefix("CLOUD_PROVIDER_").lower() or None
    out = {"region": region, "cloud": cloud, "requests_enter": routing_region}
    if region is not None and region != routing_region:
        out["placement_note"] = (f"requests enter Modal in {routing_region} and this container runs in {region}, "
                                 f"so each request also travels from {routing_region} to {region} and back")
    return out


class _AppControlMixin:
    """Loop, job holds, Modal autoscaler/router control, settings, release, and lifecycle."""

    JOB_POLL_S = 10.0
    LOOP_POLL_S = 1.0               # the background and save loops' tick (tests set it small)
    JOB_HOLD_LEAD_S = 90.0
    JOB_STATUS_GRACE_S = 600.0
    # An idle studio with unsaved work saves it and stops as soon as that has worked. Only while saving fails is it held
    # up, at most this long after it would have stopped. 0 turns the hold off.
    UNSAVED_HOLD_MAX_S = 300.0
    SAVE_NOW_TRIES = 3              # a save that a newer edit overtook is tried again
    RELEASE_JOB_WAIT_S = 3600.0
    LAST_EDIT_WAIT_S = 60.0         # a stop waits this long for the requests that were running when the door closed
    RELEASE_POLL_S = 1.0
    RELEASE_UNKNOWN_S = 300.0
    STOP_AFTER_ANSWER_S = 1.0       # a release that stops the studio waits this long first (tests set it to 0)
    JOB_ROWS_SHOWN = 8
    APPLY_RETRY_S = 15
    APPLY_EVERY_S = 300
    FRESH_AT_DOOR_S = 5.0
    REREAD_SIGN_OUTS_S = 2.0        # a passive container's door rereads the active door's sign-outs (tests set it small)

    def loop(self) -> None:
        a = _app()
        if not self.passive:
            # Save has its own thread; stalled autoscaler/Dict calls must not stop save or status.
            threading.Thread(target=self._save_loop, name="studio-save", daemon=True).start()
        last_flush = last_apply = last_restore = last_reread = 0.0
        last_hold = time.time()          # start() applies; the loop catches up on failure
        while not self.stop.wait(self.LOOP_POLL_S):
            now = time.time()
            try:
                if now - self._settings_at > (2 if self.passive else 10):
                    self.refresh_settings()
                    active = self.settings["nonpreemptible"] == self.np
                    if not self.passive and not self.retiring and not active:
                        try:
                            self.apply_to_modal(idle_s=now - self.activity_at(now))
                        except Exception as exc:       # noqa: BLE001 — retire anyway
                            print(f"[studio] autoscaler: {exc}", flush=True)
                        self.retire()
                    if self.passive and active:
                        print("[studio] passive -> active: restarting", flush=True)
                        a._stop_taking_requests()
                        return
                # its own clock: the console's status call refreshes the settings too, which would put this off
                if self.passive and now - last_reread >= self.REREAD_SIGN_OUTS_S:
                    last_reread = now
                    self.reread_sign_outs()
                if self.passive or self.retired or self.retiring:
                    continue                # only the active container speaks for the deployment
                if self._save_running is not None and self._save_facts() != self._notes_facts:
                    self.write_notes()
                if now - last_flush > 30 and self.flush_clocks(now):
                    last_flush = now
                self.poll_jobs(now)              # a running job is activity, and holds
                quiet = now - self.activity_at(now)
                warm_s = self.settings["warm_minutes"] * 60
                every = 60 if warm_s > 3600 else self.APPLY_EVERY_S
                if ((self._applied_rev != self.settings_rev and now - last_apply > self.APPLY_RETRY_S)
                        or (self.hold_wanted(now, quiet) != self.hold["held"]
                            and now - last_apply > self.APPLY_RETRY_S)
                        or (now - last_hold > every
                            and (quiet < warm_s + 600 or self._offer_since is not None
                                 or self.unsaved_hold(now)))):
                    last_apply = last_hold = now        # a failing Modal API: not every second
                    self.apply_to_modal(idle_s=quiet)
                if now - last_restore > self.APPLY_EVERY_S:
                    last_restore = now
                    with self._release_lock:
                        mine = self.release_state and not self.release_state.get("done")
                        got = [] if mine else a.restore_gpu_windows()
                    if got:
                        print(f'[studio] GPU idle windows put back: {got}', flush=True)
            except Exception as exc:               # noqa: BLE001 — keep serving
                print(f"[studio] background: {type(exc).__name__}: {exc}", flush=True)

    def poll_jobs(self, now: float, force: bool = False) -> "bool | None":
        if "kscope" not in self.procs:
            return None
        j, seq = self.jobs, self._request_seq
        if not force and (now - self._jobs_polled < self.JOB_POLL_S
                          or (seq == self._polled_seq and not j["running"])):
            return None
        self._jobs_polled = now
        try:
            rows = _app().kscope_jobs()
        except Exception as exc:                   # noqa: BLE001 — said in status, kept for a while
            self.jobs = {**j, "error": f"{type(exc).__name__}: {exc}"[:200],
                         "error_since": j["error_since"] or now}
            return False
        self._polled_seq = seq
        self.jobs = {"running": len(rows), "rows": rows[:self.JOB_ROWS_SHOWN], "read_at": now,
                     "error": None, "error_since": None}
        if rows:
            self._job_seen_at = now
        return True

    def activity_at(self, now: float) -> float:
        return max(self.last_activity,
                   min(self._job_seen_at, self.last_request + self.JOB_HOLD_MAX_S))

    def flush_clocks(self, now: float) -> bool:
        """Put the last request and the activity clock in the state Dict, each that moved since
        its last flush -> whether one did."""
        a = _app()
        act, req = self.activity_at(now), self.last_request
        moved = False
        if req > self._flushed_request:
            a.state.put(a.LAST_REQUEST_KEY, req)
            self._flushed_request, moved = req, True
        if act > self._flushed_activity:          # (the guard's idle clock reads it)
            a.state.put("last_activity", act)
            self._flushed_activity, moved = act, True
        return moved

    def restore_clocks(self) -> None:
        """At a start: the last real request and the last activity (a job's included) from the
        state Dict. A (re)start is neither. The job hold's ceiling counts from the request,
        never from a job's sighting."""
        a = _app()
        try:
            self.last_activity = float(a.state.get("last_activity") or time.time())
        except Exception:                           # noqa: BLE001
            self.last_activity = time.time()
        try:
            req = a.state.get(a.LAST_REQUEST_KEY)
            unread = False
        except Exception:                           # noqa: BLE001
            req, unread = None, True
        # A studio older than the key flushed none: its activity clock, as before. A failed
        # read takes it too, for this container only: the guess is never flushed over the
        # saved request, so the next start reads the real one again.
        self.last_request = float(req) if req else self.last_activity
        if unread:
            self._flushed_request = self.last_request
        self.last_activity = max(self.last_activity, self.last_request)

    def jobs_in_flight(self, now: float) -> int:
        j = self.jobs
        if not j["running"]:
            return 0
        if j["error"] is not None and now - (j["read_at"] or 0) > self.JOB_STATUS_GRACE_S:
            return 0
        return j["running"]

    def job_hold(self, now: float) -> "str | None":
        a = _app()
        since = self._offer_since
        if since is not None and now - since <= self.OFFER_HOLD_MAX_S:
            return (f"the start-up tutorial offer is running ({a._ago(now - since)}, held at most "
                    f"{a._ago(self.OFFER_HOLD_MAX_S)})")
        s = self.settings
        warm = s["warm_minutes"] * 60
        window = min(warm, 3600)
        since_req = now - self.last_request
        if since_req > self.JOB_HOLD_MAX_S or since_req < window - self.JOB_HOLD_LEAD_S:
            return None
        n, j = self.jobs_in_flight(now), self.jobs
        if n:
            what = f"{n} CUDA Explorer job{'s' if n != 1 else ''} running"
            if j["error"] is None:
                return what
            return (f"{what} at the last read {a._ago(now - j['read_at'])} ago; the status could "
                    f"not be read since ({j['error']}): kept up to "
                    f"{int(self.JOB_STATUS_GRACE_S // 60)} min after that read")
        tail = warm if a.GUARD_SCHEDULED else window
        if self._job_seen_at > self.last_request and now - self._job_seen_at < tail:
            return (f"the warm time after a job: {a._ago(now - self._job_seen_at)} since a "
                    f"CUDA Explorer job was last seen running, of {a._ago(tail)}")
        return None

    def unsaved_hold(self, now: float) -> "tuple[str, float] | None":
        """Why unsaved work keeps an idle studio up and until when, or None. It ends by itself when the work is
        saved, when the owner turns saving off, and UNSAVED_HOLD_MAX_S after the studio would have stopped."""
        a = _app()
        if not self.UNSAVED_HOLD_MAX_S or self.fenced or self.settings["persist_mode"] == "off":
            return None
        warm = self.settings["warm_minutes"] * 60
        window = min(warm, 3600)
        until = self.activity_at(now) + (warm if a.GUARD_SCHEDULED else window) + self.UNSAVED_HOLD_MAX_S
        # Modal counts its window from the last request, so the hold has to be there a little before it ends.
        if not self.last_request + window - self.JOB_HOLD_LEAD_S <= now < until:
            return None
        save = self.save_status(now)
        if save["state"] == "saving" and save["dirty_since"] is None:
            return None
        return (f"{a._unsaved_words(save['unsaved_files'], save['unsaved_bytes'])} not saved yet "
                f"({save['reason'] or 'a save is due'}), which keeps the studio up until {a._utc(until, now)} "
                "at most"), until

    def hold_reason(self, now: float) -> "str | None":
        """What keeps the container up now: a job, the start-up offer or unsaved work."""
        unsaved = self.unsaved_hold(now)
        return self.job_hold(now) or (unsaved[0] if unsaved else None)

    def hold_wanted(self, now: float, idle_s: float) -> bool:
        return bool(self.hold_reason(now)) or _app().warm_hold(self.settings, idle_s)

    def _tell_guard(self, now: float) -> None:
        """Put the end of the hold for unsaved work in the state Dict, where the scheduled guard reads it."""
        a = _app()
        hold = self.unsaved_hold(now)
        until = hold[1] if hold else None
        if not a.GUARD_SCHEDULED or until == self._guard_told:
            return
        try:
            if until is None:
                a.state.pop(a.UNSAVED_HOLD_KEY, None)
            else:
                a.state.put(a.UNSAVED_HOLD_KEY, until)
            self._guard_told = until
        except Exception as exc:                   # noqa: BLE001 — told again when the hold is next applied
            print(f"[studio] the guard was not told of unsaved work: {exc}", flush=True)

    def hold_status(self, now: "float | None" = None) -> dict:
        a = _app()
        now = time.time() if now is None else now
        j = self.jobs
        max_warm = a.MAX_WARM_MIN
        out = {**self.hold, "jobs": {"running": j["running"], "in_flight": self.jobs_in_flight(now),
                                     "rows": j["rows"], "read_age_s": (round(now - j["read_at"], 1)
                                                                       if j["read_at"] else None),
                                     "error": j["error"]},
               "job_hold": self.job_hold(now),
               "bound": (f"a job holds the container at most {int(self.JOB_HOLD_MAX_S // 3600)} h "
                         "after the last request, and the warm time (warm_minutes) still runs "
                         f"after that: {int(self.JOB_HOLD_MAX_S // 3600)} h plus warm_minutes at "
                         f"worst ({int((self.JOB_HOLD_MAX_S + max_warm * 60) // 3600)} h at "
                         f"warm_minutes {max_warm})")}
        if j["error"] is not None and j["running"]:
            out["note"] = (f"CUDA Explorer's status could not be read for "
                           f"{a._ago(now - (j['error_since'] or now))} ({j['error']}): the hold for "
                           f"the jobs it last reported is kept up to "
                           f"{int(self.JOB_STATUS_GRACE_S // 60)} min after its last good read")
        elif self.jobs_in_flight(now) and now - self.last_request > self.JOB_HOLD_MAX_S:
            out["note"] = (f"a job still runs, but the last request was over "
                           f"{int(self.JOB_HOLD_MAX_S // 3600)} h ago: the job hold's ceiling. "
                           "The container stops once warm_minutes pass after it (the warm time "
                           "counts the job's activity up to the ceiling): "
                           f"{int(self.JOB_HOLD_MAX_S // 3600)} h plus warm_minutes after the last "
                           "request at worst, by design")
        return out

    def apply_to_modal(self, idle_s: float, passive_ok: bool = False) -> dict:
        a = _app()
        with self._apply_lock:
            if self.retired or self.retiring or (self.passive and not passive_ok):
                return {"deferred": "the active web function's container applies it"}
            rev, s = self.settings_rev, self.current_settings()
            now = time.time()
            if self.passive:
                return a.apply_autoscaler(s, idle_s=idle_s, inactive_only=True)
            self._tell_guard(now)                   # before the hold is set, so the guard never drops it unread
            try:
                out = a.apply_autoscaler(s, idle_s=idle_s, job_hold=self.hold_reason(now))
            except Exception as exc:
                # Part of it may be set, a paid hold too. No wanted hold equals None, so the loop applies it again.
                self.hold = {"held": None, "why": f"Modal did not take the last change: {exc}"[:300], "at": now}
                raise
            self.hold = {"held": bool(out.get("held")), "why": out.get("why"), "at": now}
            if self.release_state and not self.release_state.get("done"):
                out["kbox_router"] = {"deferred": "a release is running"}
                return out
            try:
                self.kbox_router = a.apply_kbox_router(s)
            except Exception as exc:                # noqa: BLE001 — the studio's part is set
                self.kbox_router = {"managed": None, "why": f"{type(exc).__name__}: {exc}"}
            out["kbox_router"] = self.kbox_router
            self._applied_rev = rev
            return out

    def current_settings(self) -> dict:
        return self.settings

    def refresh_settings(self) -> None:
        try:
            self.adopt_settings(*_app().load_settings_rev())
        except Exception:                           # noqa: BLE001 — keep the last
            pass

    def adopt_settings(self, n: int, s: dict) -> None:
        with self._adopt_lock:
            newer = n > self.settings_rev and self.settings_rev >= 0
            if n >= self.settings_rev:
                self.settings, self.settings_rev = s, n
            self._settings_at = time.time()
            if newer:   # after adopting: the notes it publishes say the new mode
                self.mark_dirty()           # the next sync copies them to the Volume

    def _settings_copy_path(self) -> str:
        a = _app()
        return os.path.join(a.VOL, a.SETTINGS_COPY)

    def write_settings_copy(self) -> bool:
        want = dict(self.settings)
        if want == self._settings_copied:
            return False
        from rsi_core.io import atomic_write_json
        path = self._settings_copy_path()
        os.makedirs(os.path.dirname(path), exist_ok=True)
        # never flushed here: the Volume's commit is what makes this copy of the Dict's settings last
        atomic_write_json(path, {"settings": want, "rev": self.settings_rev, "at": time.time()},
                          fsync=False)
        self._settings_copied = want
        return True

    def read_settings(self) -> None:
        """The owner's settings, before anything is restored or saved. The defaults may save less than the owner chose,
        and a save under them would replace the fuller copy. So a start that can't read the settings fails, and Modal
        starts another container."""
        for left in (2, 1, 0):
            previous_read = self._settings_at
            try:
                self.recover_settings()
                if self._settings_at == previous_read:     # else it has just read them
                    self.refresh_settings()
                if self.settings_rev < 0:
                    raise RuntimeError("the Dict with the settings does not answer")
                return
            except Exception as exc:               # noqa: BLE001 — said, then tried again or raised
                print(f"[studio] settings recovery: {type(exc).__name__}: {exc}", flush=True)
                if not left:
                    raise
                time.sleep(1)

    def recover_settings(self) -> bool:
        """Put the Volume's copy of the settings back when the Dict lost them (unused for 7 days). False when the Dict has
        them or there is no copy that can be used. A failed read raises, because it doesn't say that there is no copy."""
        a = _app()
        store = a._settings_store()
        n, got = store.head()
        if (n or got is not None) and not a._installer_only(n, got):
            # This is the same versioned read as load_settings_rev. Retain
            # it so the normal start needs only one walk of the remote Dict.
            self.adopt_settings(n, a._merged(got))
            return False
        try:
            a.data_vol.reload()
            with open(self._settings_copy_path()) as f:
                raw = json.load(f)["settings"]
            items = list(raw.items())
        except (FileNotFoundError, ValueError, KeyError, TypeError, AttributeError):
            return False
        self._settings_copied = raw

        def restore(cur, m):
            if m != n and not a._installer_only(m, cur):
                raise a._NewerSettings()
            saved = dict(a.DEFAULTS)
            for k, v in items + list((cur or {}).items()):   # the installer's ask is the newer
                try:
                    saved = a.check_settings({k: v}, saved)
                except (ValueError, TypeError):
                    pass
            return saved
        try:
            self.adopt_settings(*store.update(restore))
        except a._NewerSettings:
            return False                       # whole settings got there first: they stand
        self.boot["settings_recovered"] = True
        print("[studio] settings recovered from the Volume (the Dict had none)", flush=True)
        return True

    def hooks(self):
        import frontdoor
        dep = self

        class H(frontdoor.Hooks):
            def on_request(self):
                dep.last_activity = dep.last_request = time.time()
                dep._request_seq += 1          # the loop reads the serve's jobs again

            def on_mutation_start(self):
                with dep._dirty_lock:
                    dep._active_mutations += 1

            def on_mutation_done(self):
                dep._request_seq += 1
                try:
                    dep.mark_dirty()
                finally:
                    with dep._dirty_lock:
                        dep._active_mutations = max(0, dep._active_mutations - 1)
                        if not dep._active_mutations:
                            dep._mutations_drained.notify_all()

            def unavailable(self):
                # A released studio stops without asking again, so it takes no edit that it may be unable to save.
                # One that hands over to the other web function sends people there (redirect_elsewhere).
                released = dep.retiring and dep.current_settings()["nonpreemptible"] == dep.np
                return dep.fenced or ("it is stopping" if dep._closing or released else None)

            def redirect_elsewhere(self, host=None):
                s = dep.current_settings()
                if s["nonpreemptible"] == dep.np or not host:
                    return None
                a = _app()
                return other_web_host(host, dep.np, (a.WEB_LABEL, a.WEB_NP_LABEL))

            def status(self):
                return dep.status()

            def backend_ready(self, backend, wait_s):
                end = time.time() + wait_s
                while backend == frontdoor.VIEWER and not dep.viewer_up.is_set():
                    if dep.viewer_failed or "viewer" not in dep.procs or time.time() > end:
                        return False
                    dep.viewer_up.wait(0.1)
                return True

            def update_settings(self, body):
                return dep.update_settings(body)

            def delete_saved(self, body):
                return dep.delete_saved(body)

            def save(self, body):
                return dep.save(body)

            def release(self, body):
                return dep.release(body)
        return H()

    def save(self, body: dict) -> dict:
        """Save now, for the console and deploy.py before they stop the studio -> save_now's answer, and the jobs that
        ran when it began, because a job writes its results later."""
        if body:
            raise ValueError("a save takes no fields: send {}")
        if self.retiring and self.release_state and not self.release_state.get("done"):
            raise ValueError("a release is stopping the studio, and it saves first; status shows it")
        if self.passive or self.retired or self.retiring:
            raise ValueError("the active web function's container does this; retry")
        self.poll_jobs(time.time(), force=True)
        jobs = self.hold_status()["jobs"]
        return {"save": self.save_now(), "jobs": jobs}

    def save_now(self) -> dict:
        """Save, and say whether everything that was there at the call is saved: ``state`` is "saved", "unsaved", or
        "off" when the owner turned saving off, and ``line`` says it in words. Somebody may go on editing meanwhile.
        Those edits wait for the next save, or for the exit's, like the ones after this answer. A save that hangs
        counts as unsaved after STALLED_AFTER_S."""
        if self.settings["persist_mode"] == "off":
            return {"state": "off", "line": "saving is off, so changes since the last saved copy are not kept"}
        got, asked = [], time.time()
        worker = threading.Thread(target=lambda: got.append(self._save_and_look(asked)), name="studio-save-now",
                                  daemon=True)
        worker.start()
        worker.join(self.STALLED_AFTER_S)
        return got[0] if got else self._still_unsaved(
            None, f"the save has not finished in {_app()._ago(self.STALLED_AFTER_S)}")

    def _save_and_look(self, asked: float) -> dict:
        for turn in range(self.SAVE_NOW_TRIES):
            if turn:
                self.stop.wait(self.RELEASE_POLL_S)
            try:
                rep = self.sync()
                left = {**self._uncommitted, **self._pending_paths()}
            except Exception as exc:               # noqa: BLE001 — said in the answer
                rep, left = {"refused": f"{type(exc).__name__}: {exc}"[:300]}, None
                continue
            # Every agent call adds a line to the call log, so a newer line in it is no unsaved work.
            left.pop(self.persist.ACTIVE_CALL_LOG, None)
            if self._commit_pending or rep.get("failed") or rep.get("commit_error"):
                continue
            # A good save that began after the question has all that was there then, so what is left is newer.
            if not left or (not rep.get("refused") and (self._last_good_at or 0) >= asked):
                newer = left and (f". {_app()._unsaved_words(len(left), sum(left.values()))} newer, and the next save "
                                  "takes that") or ""
                left_out = [rep["left_out"]] if rep.get("left_out") else []
                if rep.get("evicted"):
                    left_out.append(f"{rep['evicted']} older run history file(s) are left out, because the storage cap "
                                    "has no room for them.")
                if not left_out:
                    return {"state": "saved", "line": "everything is saved" + newer}
                warning = " ".join(left_out)
                return {"state": "saved", "warning": warning,
                        "line": f"everything that the saved copy has room for is saved{newer}. {warning}"}
        facts = self._save_facts()
        why = rep.get("refused") or (None if facts["overtaken"] else facts["reason"])
        return self._still_unsaved(left, why or "the workspace kept changing while it was saved",
                                   overtaken=why is None)

    def _still_unsaved(self, left: "dict | None", why: str, overtaken: bool = False) -> dict:
        """save_now's answer for the files ``left``, None when they can't be read. ``overtaken`` when newer edits
        are the only reason, so a later try may do."""
        files, size = (None, None) if left is None else (len(left), sum(left.values()))
        return {"state": "unsaved", "files": files, "bytes": size, "why": why, "overtaken": overtaken,
                "line": f"{_app()._unsaved_words(files, size)} not saved: {why}"}

    def release(self, body: dict) -> dict:
        a = _app()
        what, discard = body.get("what"), body.get("discard_unsaved", False)
        if what not in a.RELEASE_WHAT:
            raise ValueError(f"what is one of {', '.join(a.RELEASE_WHAT)}")
        if not isinstance(discard, bool):
            raise ValueError("discard_unsaved is true or false")
        if a.CPU_ONLY and what in ("router", "gpus"):
            raise ValueError(f"{what}: nothing to release, because {a.CPU_ONLY_WHY} "
                             "(release studio stops the studio)")
        with self._release_lock:
            if self.release_state and not self.release_state.get("done"):
                raise ValueError("a release is already running; status shows it")
            if self.passive or self.retired or self.retiring:
                raise ValueError("the active web function's container does this; retry")
            before, self.release_state = self.release_state, {"what": what, "started_at": time.time(), "done": False,
                                                              "results": []}
            try:
                threading.Thread(target=self._run_release, args=(what, discard), name="studio-release",
                                 daemon=True).start()
            except RuntimeError:                    # the container can start no thread now, so nothing runs
                self.release_state = before
                raise
        return {"release": self.release_state}

    def _run_release(self, what: str, discard: bool) -> None:
        """:meth:`_release`, whose failure ends it in words, so that a later release may start."""
        try:
            self._release(what, discard)
        except Exception as exc:                    # noqa: BLE001 — said in the release's state
            if self.release_state["done"]:
                raise
            self._keep_studio([r for r in self.release_state["results"] if r["what"] != "studio"],
                              f"not stopped: {type(exc).__name__}: {exc}")

    def _release(self, what: str, discard: bool = False) -> None:
        """``discard`` stops the studio without asking whether its work is saved or a job runs. The exit handler still
        tries to save."""
        a = _app()
        self._after_door_done.wait(60)
        s, res = self.current_settings(), []
        waited = None
        if what in ("studio", "all"):
            waited, refused = (None, None) if discard else self._wait_for_jobs(res)
            if refused:
                self._keep_studio(res, refused)
                return
            saved = self._save_before_stop(res, discard)
            if saved is None:
                return
        try:   # the guard (when scheduled) leaves the router alone meanwhile
            a.state.put(a.RELEASING_KEY, time.time() + 2 * a.RELEASE_WAIT_S + 4 * 60 + 60)
        except Exception:                           # noqa: BLE001
            pass
        steps = []
        if a.CPU_ONLY and what == "all":
            res.append({"what": "router and GPUs", "result": "none: " + a.CPU_ONLY_WHY})
        elif what in ("router", "all"):
            steps.append(("router", lambda: [a.release_router(s, restore=(what != "all"))]))
        if what in ("gpus", "all") and not a.CPU_ONLY:
            steps.append(("GPUs", a.release_gpus))
        for label, step in steps:                   # one failing does not skip the other
            try:
                res.extend(step())
            except Exception as exc:                # noqa: BLE001
                res.append({"what": label, "result": f"error: {type(exc).__name__}: {exc}"})
            self.release_state["results"] = list(res)
        try:
            a.state.pop(a.RELEASING_KEY)
        except Exception:                           # noqa: BLE001
            pass
        self.release_state.update(results=res, finished_at=time.time())
        if what == "all":                           # people went on working while the router and GPUs stopped
            if not discard:
                again, refused = self._wait_for_jobs(res)
                if refused:
                    self._keep_studio(res, refused)
                    return
                waited = again or waited
            saved = self._save_before_stop(res, discard)
            if saved is None:
                return
        if what in ("studio", "all"):
            # The save above took a while with the door open. This one, behind a closed door, has what was made
            # meanwhile. The exit's time would not do for that in a studio with many files.
            saved = None
            try:
                while not self._close_the_door(discard):
                    again, refused = self._wait_for_jobs(res)
                    if refused:
                        self._keep_studio(res, refused)
                        return
                    waited = again or waited
                saved = self._save_before_stop(res, discard)
            finally:
                if saved is None:
                    self.retiring = False           # it stays up and takes requests again
            if saved is None:
                return
            try:                                    # while it is retiring, no apply puts a hold back
                self.end_hold("WebNP" if s["nonpreemptible"] else "Web")    # after a switch, the other one has it
            except Exception:                       # noqa: BLE001
                pass
            self.release_state["results"] = [*res, {"what": "studio", "result": f"stopping: {saved}. The next request "
                                             "starts it again" + (f" ({waited})" if waited else "")}]
            self.release_state["done"] = True
            print("[studio] released: stopping", flush=True)
            time.sleep(self.STOP_AFTER_ANSWER_S)    # the answer that started it is out
            a._stop_taking_requests()               # the exit handler saves and lets go of the lease
        else:
            self.release_state["done"] = True

    def _close_the_door(self, discard: bool) -> bool:
        """Take no more requests, and let the edits still running end. False when a job began since the release last
        looked, or no read says whether one did: the door is open again then, and the release waits for that too."""
        with self._apply_lock:                      # an apply under way ends first
            self.retiring = True
        if discard:
            return True
        # The jobs are read before the wait, so that a long one doesn't keep the door closed, and after it, because a
        # request that ends may leave a job behind.
        for wait_s in (0, self.LAST_EDIT_WAIT_S):
            with self._mutations_drained:
                self._mutations_drained.wait_for(lambda: not self._active_mutations, timeout=wait_s)
            now = time.time()
            known = self.poll_jobs(now, force=True)     # None without a serve, False when it doesn't answer
            in_time = now - self.release_state["started_at"] <= self.RELEASE_JOB_WAIT_S
            if known is False or known and self.jobs["running"] and in_time:
                self.retiring = False
                return False
        return True

    def _save_before_stop(self, res: list, discard: bool) -> "str | None":
        """Save, and say in what state the studio stops. None when work stays unsaved: the release then ended, and
        its state says why and how much."""
        if discard:
            return "what isn't saved is lost, as asked"
        self.release_state["results"] = [*res, {"what": "studio", "result": "saving before the stop"}]
        got = self.save_now()
        if got["state"] != "unsaved":
            return got["line"]
        self.release_state["unsaved"] = got
        self._keep_studio(res, "not stopped: " + got["line"])
        return None

    def _keep_studio(self, res: list, why: str) -> None:
        """End a release without a stop."""
        res.append({"what": "studio", "result": why})
        self.release_state.update(results=res, finished_at=time.time(), done=True)
        self._applied_rev = None                    # the loop gives a stopped router its idle time back
        print(f"[studio] release {self.release_state['what']}: {why}", flush=True)

    def _wait_for_jobs(self, res: list) -> tuple:
        a = _app()
        t = time.time()
        ok = self.poll_jobs(t, force=True)
        if ok is None or (ok and not self.jobs["running"]):
            return None, None                    # no serve here, or nothing runs
        known = ok                               # a read has answered during this wait

        def show():
            j = self.jobs
            if ok:
                n = j["running"]
                names = ", ".join(sorted({f"{r.get('op')} {r.get('name') or ''}".strip()
                                          for r in j["rows"]})) or "?"
                left = max(0.0, self.release_state["started_at"] + self.RELEASE_JOB_WAIT_S - time.time())
                text = (f"waiting: {n} job{'s' if n != 1 else ''} running in CUDA Explorer "
                        f"({names}); the studio stops when they finish (at most "
                        f"{math.ceil(left / 60)} min). Cancel them to stop it "
                        "sooner")
            else:
                text = (f"waiting: can't tell whether a job is running (the serve's lanes "
                        f"could not be read: {j['error']}); the studio stops once a read says "
                        "none runs" + ("" if known else
                                       f", and the release is refused if none answers within "
                                       f"{int(self.RELEASE_UNKNOWN_S // 60)} min"))
            self.release_state["results"] = list(res) + [{"what": "studio", "result": text}]
        show()
        while not self.stop.wait(self.RELEASE_POLL_S):
            now = time.time()
            ok = self.poll_jobs(now, force=True)
            if ok is None or (ok and not self.jobs["running"]):
                return f"after the jobs in flight finished: waited {a._ago(now - t)}", None
            known = known or ok
            if not known and now - t > self.RELEASE_UNKNOWN_S:
                return None, ("refused: can't tell whether a job is running; not releasing (no "
                              f"read of the serve's lanes answered in {a._ago(now - t)}: "
                              f"{self.jobs['error']}). Retry, or stop its jobs first")
            if known and now - self.release_state["started_at"] > self.RELEASE_JOB_WAIT_S:       # an hour in all
                return f"its jobs still ran after {a._ago(now - self.release_state['started_at'])}: stopped anyway", None
            show()
        return None, "refused: the studio is already stopping"

    def status(self) -> dict:
        a = _app()
        self.refresh_settings()    # the owner's call, not every request's: a fresh read
        s = self.current_settings()
        try:
            used = self.persist.saved_usage(f"{a.VOL}/kscope-items-v2", legacy=f"{a.VOL}/kscope")
        except (OSError, RuntimeError):
            used = None
        last = self.last_sync or {}
        warn = " ".join(w for w in (last.get("refused") or last.get("warning"),
                                    self.boot.get("restore_warning")) if w) or None
        boot = {**self.boot, **({"tutorials": a.tutorials_now(self.boot["tutorials"])}
                                if "tutorials" in self.boot else {})}
        return {"app": a.APP_NAME, "settings": s, "settings_rev": self.settings_rev,
                **({"cpu_only": True} if a.CPU_ONLY else {}),
                "container": {"web_function": self.cls_name, "nonpreemptible": self.np,
                              "up_s": round(time.time() - self.boot["t0"], 1), "boot": boot,
                              "retiring": self.retiring, **placement(a.ROUTING_REGION)},
                "idle_s": round(time.time() - self.activity_at(time.time()), 1),
                "fenced": self.fenced, "retired": self.retired, "passive": self.passive,
                "volume": {"used_bytes": used, "cap_bytes": s["persist_cap_mb"] << 20, "warning": warn,
                           "saved_copy_newest": self.boot.get("saved_copy_newest"),
                           "save": self.save_status(), "last_sync": self.last_sync},
                "kbox_router": ({"managed": False, "why": a.CPU_ONLY_WHY} if a.CPU_ONLY else self.kbox_router),
                "release": self.release_state, "hold": self.hold_status(), "restart": self.restart,
                "guard": a.guard_status(s), "memory": a.memory_status(s),
                "limits": {"warm_minutes": [1, a.MAX_WARM_MIN], "kbox_router": list(a.KBOX_ROUTERS),
                           "persist_cap_mb": [16, self.persist.MAX_CAP_MB], "persist_modes": list(self.persist.MODES),
                           "memory_request_gib": [a.MEMORY_REQUEST_MIN_GIB, a.MEMORY_REQUEST_MAX_GIB]},
                "notes": {"nonpreemptible": "3x the CPU and memory price; normally not worth it: a "
                          "preempted container restarts in seconds and nothing persisted is lost",
                          **({"cpu_only": a.CPU_ONLY_WHY} if a.CPU_ONLY else {})}}

    def delete_saved(self, body: dict) -> dict:
        a = _app()
        if body.get("confirm") != "delete the saved copy":
            raise ValueError('send {"confirm": "delete the saved copy"} to delete it')
        if not self.sync_lock.acquire(timeout=self.SYNC_LOCK_WAIT_S):
            raise ValueError("a save in progress holds the saved copy (status volume.save "
                             "says where it is); try again")
        try:
            if self.passive or self.retired or self._closing or not self.holds_lease():
                raise ValueError("this container does not hold the data lease")
            saved, mode = f"{a.VOL}/kscope-items-v2", self.settings["persist_mode"]
            try:                                      # the long reads, and with saving still on
                self.persist.deletion_open(saved)
                n = sum(1 for _path in self.persist.saved_files(saved, legacy=f"{a.VOL}/kscope"))
            except Exception as exc:
                raise ValueError(f"nothing was deleted, because the saved copy can't be read ({exc})") from exc
            self.adopt_settings(*a.write_settings(lambda cur, n: dict(cur, persist_mode="off")))
            try:
                self.persist.delete_saved(saved, legacy=f"{a.VOL}/kscope", still_mine=self.holds_lease,
                                          commit=a.data_vol.commit)
            except Exception as exc:
                why = f"{type(exc).__name__}: {exc}"
                try:
                    began, unfinished = self.persist.deletion_began(saved), self.persist.deletion_open(saved)
                except OSError:
                    self._deletion_unsure = True
                    self.mark_dirty()                           # the next save looks again, and finishes one that did begin
                    raise ValueError(f"it can't be known whether the deletion began ({why}), and saving is off. Look at "
                                     "the status again, and turn saving on under Settings to keep new work") from exc
                if not began:
                    self._retire_due = True
                    try:
                        self.adopt_settings(*a.write_settings(lambda cur, n: dict(cur, persist_mode=mode)))
                    except Exception as failed:
                        raise ValueError(f"nothing was deleted ({why}), but saving is off and could not be turned on "
                                         f"again ({failed}): turn it on under Settings") from exc
                    raise ValueError(f"nothing was deleted ({why})") from exc
                if not unfinished:                    # only a commit or the removal of nameless trees is left
                    self._forget_saves()
                    self._commit_pending = True
                self._retire_due = True
                self.mark_dirty()                               # the next save finishes it
                raise ValueError("the deletion has begun and saving is off, but it isn't finished "
                                 f"({type(exc).__name__}: {exc}). The studio goes on trying to finish it") from exc
            self._forget_saves()                      # before anything else can fail
            self._commit_pending = True               # the settings copy, which the next save writes and commits if this fails
            if not self.holds_lease():
                raise ValueError("the saved copy is deleted, but this container's data lease was late or lost right "
                                 "after it: look at the status again")
            self.write_settings_copy()                # saving off survives a week away
            a.data_vol.commit()
            self._commit_pending = False
        finally:
            self.sync_lock.release()
        return {"deleted_files": n, **self.status()}

    def update_settings(self, body: dict) -> dict:
        a = _app()
        body = dict(body)
        if_rev = body.pop("if_rev", None)
        if isinstance(if_rev, bool) or not isinstance(if_rev, int):
            raise ValueError("send if_rev, the settings revision from status (settings_rev): "
                             "a save names the settings it saw")
        discard = body.pop("discard_unsaved", False)
        if not isinstance(discard, bool):
            raise ValueError("discard_unsaved is true or false")
        save = None
        if "nonpreemptible" in body and body["nonpreemptible"] != self.current_settings()["nonpreemptible"]:
            # The switch ends this container, and the other web function opens the saved copy. A passive container has
            # nothing to save, and takes the switch back when the other web function can't start.
            if self.passive and not discard:
                raise ValueError("only the active web function's container can switch nonpreemptible, because it "
                                 "saves its work first")
            save = None if discard else self.save_now()
            if save and save["state"] != "saved":
                raise ValueError(f"not switched: {save['line']}. The other web function would start without it. Try "
                                 "again when it is saved, or send discard_unsaved: true to lose it")
            now, modes = self.current_settings(), self.persist.MODES
            new = a.check_settings(body, now)
            if save and (new["persist_cap_mb"] < now["persist_cap_mb"]
                         or modes.index(new["persist_mode"]) < modes.index(now["persist_mode"])):
                # That save ran under the old settings, so it can't say what the new ones leave out. With saving off, the
                # exit would also lose what a request still running here writes after it.
                raise ValueError("not switched: the same change also saves less, so files may be left out and lost with "
                                 "the switch. Change what is saved first, look at the status, and switch after it, or "
                                 "send discard_unsaved: true")

        def change(cur, n):
            if if_rev != n:
                raise a.StaleSettings("the settings changed since this page read them (another "
                                      "page, a deletion of the saved copy or the other web "
                                      "function): look at them again and save again")
            if a.CPU_ONLY:
                kbox = [k for k in a.KBOX_SETTINGS if k in body and body[k] != cur.get(k)]
                if kbox:
                    raise ValueError(f"{', '.join(kbox)} sets KernelBox's router, and {a.CPU_ONLY_WHY}")
            return a.check_settings(body, cur)
        self.adopt_settings(*a.write_settings(change))
        try:
            auto = self.apply_to_modal(idle_s=0.0)
        except Exception as exc:                   # noqa: BLE001 — saved; the loop retries
            auto = {"error": f"{type(exc).__name__}: {exc}", "retry": "within a minute"}
        new = self.current_settings()           # this write's, or a newer one's
        if any(k in body for k in ("persist_mode", "persist_cap_mb")) and new["persist_mode"] != "off":
            try:
                self.sync()
            except Exception as exc:               # noqa: BLE001 — the settings hold, and the status says what failed
                print(f"[studio] save after a settings change: {type(exc).__name__}: {exc}", flush=True)
        out = self.status()
        out["autoscaler"] = auto
        if save and save.get("warning"):
            out["saved_first"] = save               # what the switch loses
        return out

    def before_snapshot(self) -> None:
        a = _app()
        t = time.time()
        import frontdoor  # noqa: F401
        import persist  # noqa: F401
        self.start_viewer(wait=False)
        self.start_zygote(warm=a.SNAPSHOT)
        if a.SNAPSHOT:
            self.wait_viewer()
            self.wait_zygote()
        self.boot["pre_snapshot_s"] = round(time.time() - t, 2)
        self.boot["snapshot_at"] = time.time()

    def reread_sign_outs(self) -> None:
        """Brings the sign-outs the active door saved since into this passive container's door. The Volume is
        reloaded first, because a container sees another's commits only after a reload; one that fails (a file
        open on the Volume) leaves the door reading the copy this container already has, and is said once."""
        import frontdoor
        try:
            _app().data_vol.reload()
        except Exception as exc:                   # noqa: BLE001 — read what this container sees
            said = f"[studio] sign-outs: Volume reload: {type(exc).__name__}: {exc}"
            if said != getattr(self, "_reload_said", None):
                print(said, flush=True)
                self._reload_said = said
        frontdoor.reread_signed_out(self.door)

    def _serve_frontdoor(self, actor_key: bytes, *, passive: bool = False) -> None:
        import frontdoor
        a = _app()
        # The active door keeps its sign-outs on the data Volume, beside the settings' copy, so a copy of a
        # signed-out cookie stays refused after the container restarts. Modal commits the Volume in the
        # background and when the container stops. A passive door, which runs only while the other web
        # function takes over, reads that file and keeps its own sign-outs in memory, so the file has one
        # writer; its loop rereads the file every REREAD_SIGN_OUTS_S (reread_sign_outs), because a passive
        # container can outlive a later sign-out at the active door.
        door_dir = os.path.join(a.VOL, os.path.dirname(a.SETTINGS_COPY))
        try:
            if not passive:
                os.makedirs(door_dir, exist_ok=True)
        except OSError as exc:
            print(f"[studio] sign-outs last until this container stops: {exc}", flush=True)
            door_dir = None
        srv = self.door = frontdoor.make_server("0.0.0.0", a.PORT, self.tokens, actor_key, self.hooks(),
                                                signed_out_dir=door_dir, signed_out_read_only=passive)
        frontdoor.serve_in_thread(srv)
        self.boot["clock"]["app_ready"] = time.time()
        threading.Thread(target=self.loop, name="studio-bg", daemon=True).start()
        if not passive:
            self.boot["door_s"] = round(time.time() - self.boot["t0"], 2)
            self._after_door_done.clear()
        threading.Thread(target=self.after_door, args=(passive,) if passive else (),
                         name="studio-after-door", daemon=True).start()

    def end_hold(self, web_function: str) -> None:
        """Let Modal scale a web function to zero again. The hold is Modal's setting, so it outlives the container."""
        a = _app()
        a.modal.Cls.from_name(a.APP_NAME, web_function)().update_autoscaler(min_containers=0)

    def start(self) -> None:
        a = _app()
        # Snapshot restoration must refresh this container's clocks and fencing identity.
        self.boot["t0"] = time.time()
        self.boot["clock"] = {"container_start": a._proc_start_unix("1"),
                              "image_ready": a._IMAGE_READY_AT}
        self.me = (f"{self.cls_name}:{os.environ.get('MODAL_TASK_ID', '')}:"
                   f"{secrets.token_hex(6)}")
        self.boot["snapshots"] = a.SNAPSHOT
        self.watch_kbox_url_if_pending()
        if a.SNAPSHOT and "snapshot_at" in self.boot:
            age = self.boot["t0"] - self.boot["snapshot_at"]
            self.boot["snapshot"] = "restored" if age > 20 else "taken at this start"
            self.boot["snapshot_age_s"] = round(age, 1)
        self._ensure_viewer()
        t = time.time()
        self.read_settings()
        self.boot["settings_s"] = round(time.time() - t, 2)
        if self.settings["nonpreemptible"] != self.np:
            self.passive = True
            z = self.procs.pop("zygote", None)      # a passive container serves no KernelScope
            if z is not None:
                z.kill()
            self.boot["passive"] = True
            print("[studio] passive: the other web function is active", flush=True)
            self._serve_frontdoor(b"", passive=True)
            return
        t = time.time()
        self.acquire_lease()
        self.boot["lease_s"] = round(time.time() - t, 2)
        # A retiring owner may flush activity until it releases the lease.
        # Read those clocks alongside the independent Volume restore. Both
        # must have settled before the first request can touch the workspace.
        from concurrent.futures import ThreadPoolExecutor

        def clocks():
            started = time.monotonic()
            self.restore_clocks()
            return round(time.monotonic() - started, 2)

        try:
            self.start_heartbeat()
            with ThreadPoolExecutor(max_workers=1, thread_name_prefix="studio-clocks") as pool:
                pending = pool.submit(clocks)
                self.restore()
                self.boot["clocks_s"] = pending.result()
            self.note_restart()                    # before the serve starts: it reads the file
            self.mark_dirty()                      # the first sync writes the settings' copy
            t = time.monotonic()
            self.seed_examples()
            self.boot["seed_examples_s"] = round(time.monotonic() - t, 4)
            self.install_endpoint_key()            # a restored snapshot may have lost the file
            self.start_serves()
            if time.time() - self._settings_at > self.FRESH_AT_DOOR_S:
                self.refresh_settings()
            self._serve_frontdoor(self.actor_key)
        except Exception:
            # A container that was killed during a hold left it at Modal, which would start a studio that can't start
            # again and again, with nobody using it. A request still starts it. The hold may be another container's by
            # now if this one lost the lease.
            try:
                if not self.lease.lost():
                    self.end_hold(self.cls_name)
            except Exception as exc:               # noqa: BLE001 — the failed start itself is what counts
                print(f"[studio] the hold was not ended: {exc}", flush=True)
            raise
        self.boot["total_s"] = round(time.time() - self.boot["t0"], 2)
        # The notes written by restore predate the editor and the first ready request.
        self.write_notes()
        print(f"[studio] up: {json.dumps(self.boot)}", flush=True)
        # after the door, so the offer never delays the first page
        threading.Thread(target=self.offer_tutorials, name="studio-tutorials", daemon=True).start()

    def after_door(self, passive: bool = False) -> None:
        a = _app()
        t = time.time()
        try:
            if passive:
                idle = time.time() - float(a.state.get("last_activity") or 0)
                self.apply_to_modal(idle_s=idle, passive_ok=True)
            else:
                self.refresh_settings()
                self.apply_to_modal(idle_s=time.time() - self.activity_at(time.time()))
        except Exception as exc:                   # noqa: BLE001
            print(f"[studio] autoscaler: {exc}", flush=True)
        finally:
            self._after_door_done.set()
        self.boot["after_door_s"] = round(time.time() - t, 2)

    def _tell_serves_to_stop(self) -> None:
        if self._serves_told_at is None:
            self._serves_told_at = time.time()
            for p in list(self.procs.values()):
                p.terminate()

    def _stop_serves(self) -> None:
        """End every serve: all of them together get SERVE_STOP_S from their signal, within the exit's time."""
        self._tell_serves_to_stop()
        procs = list(self.procs.values())
        end = min(self._serves_told_at + self.SERVE_STOP_S, time.time() + self._exit_left())
        for p in procs:
            try:
                p.wait(timeout=max(0.1, end - time.time()))
            except subprocess.TimeoutExpired:
                p.kill()
                try:
                    p.wait(timeout=1)                # a killed serve writes nothing more once it is reaped
                except subprocess.TimeoutExpired:
                    pass
        self._serves_gone = True

    def _final_save(self) -> dict:
        """One save of the exit handler. ``why`` says what it left unsaved, and is None when nothing is."""
        try:
            # A restore that failed or never ended leaves part of the saved copy on the disk at most.
            # Saving that would replace the whole copy with it.
            rep = (self.sync(final=True) if self._last_good_at is not None else
                   {"refused": "the saved copy was not restored, so it is left as it is"})
        except Exception as exc:                   # noqa: BLE001 — said in the lease's record
            print(f"[studio] final sync failed: {exc}", flush=True)
            rep = {"refused": f"{type(exc).__name__}: {exc}", "raised": True}
        why = [w for w in (rep.get("refused"),
                           rep.get("commit_error") and f"the Volume commit failed: {rep['commit_error']}",
                           rep.get("failed") and f"{rep['failed']} file(s) not copied",
                           rep.get("stopped") and "the copy did not finish in time") if w]
        return {**rep, "why": "; ".join(why)[:300] or None}

    def shutdown(self) -> None:
        """The exit handler. The edits are saved first, while the serves still run, because Modal may end the
        container before they stop. A second save takes what the serves wrote as they closed. It is tried again
        while there is time, as long as what stopped it may pass."""
        if self.passive or self.retired:
            self.stop.set()
            for p in self.procs.values():
                p.terminate()
            return
        self._closing = time.time()      # no new request is taken, and a queued background save no longer runs
        with self._mutations_drained:    # and one that waits for an edit to end stops waiting
            self._mutations_drained.notify_all()
        rep = self._final_save()
        self._stop_serves()
        while not rep.get("lock_busy"):
            rep = self._final_save()
            may_pass = any(rep.get(k) for k in ("source_changed", "lease_late", "failed", "commit_error", "raised"))
            if not may_pass or self._exit_left() <= 1:
                break
            if not rep.get("source_changed"):
                time.sleep(1)                      # the heartbeat goes on meanwhile
        if rep["why"]:
            print(f"[studio] final save: {rep['why']}", flush=True)
        # The heartbeat ran until here, so that no other container took the lease beside a slow commit.
        self.stop.set()
        hb = self._heartbeat_thread
        if hb is not None:
            hb.join(min(5, max(0.1, self._exit_left())))
        if rep.get("lock_busy"):
            keep = "another save may still write"
        elif self._commit_pending or self._removal_pending:
            keep = "the Volume holds a copy that was not committed, and Modal may still write it"
        elif hb is not None and hb.is_alive():
            keep = "its heartbeat has not ended"
        else:
            self.release_lease({"final_save": rep["why"] or "ok"})
            return
        # Whatever still reaches the Volume lands before the next container may take the lease.
        print(f"[studio] the data lease left to expire: {keep}", flush=True)
