"""The Modal studio's front door (studio/cloud/frontdoor.py), built as studio/cloud/_app_control.py builds it:
an owner token, one agent token and no person registry. Two echo servers stand in for KernelScope and the
ISA viewer and answer with the request they received, so a test can see what the door forwards."""
from __future__ import annotations

import html
import json
import sys
import threading
import time
import types
import urllib.error
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.append(str(ROOT / "studio/cloud"))

import door_preview  # noqa: E402
import frontdoor  # noqa: E402

OWNER = "kgs-" + "test-owner-token-0123456789abcdefghijklmn"
AGENT = "kgs-" + "test-agent-token-0123456789abcdefghijklmn"
ACTOR_KEY = b"test-actor-key-0123456789abcdef"


class Echo(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def _any(self):
        n = int(self.headers.get("Content-Length") or 0)
        if n:
            self.rfile.read(n)
        body = json.dumps({"path": self.path, "headers": [[k, v] for k, v in self.headers.items()]}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    do_GET = do_POST = _any

    def log_message(self, *args):
        pass


def _serve(srv):
    threading.Thread(target=srv.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True).start()
    return srv


@pytest.fixture(scope="module")
def backends():
    servers = [_serve(ThreadingHTTPServer(("127.0.0.1", 0), Echo)) for _ in range(2)]
    saved = frontdoor.KSCOPE, frontdoor.VIEWER
    frontdoor.KSCOPE, frontdoor.VIEWER = (s.server_address for s in servers)
    yield
    frontdoor.KSCOPE, frontdoor.VIEWER = saved
    for s in servers:
        s.shutdown()
        s.server_close()


class Door:
    """A running door on a free loopback port; ``request`` returns (status, headers, body)."""

    def __init__(self, signed_out_dir=None, signed_out_read_only=False, **options):
        tokens = frontdoor.Tokens(json.dumps({"owner": OWNER, "agents": {"agent": {"token": AGENT}}}))
        self.srv = _serve(frontdoor.make_server("127.0.0.1", 0, tokens, ACTOR_KEY, frontdoor.Hooks(),
                                                signed_out_dir=signed_out_dir,
                                                signed_out_read_only=signed_out_read_only, **options))
        self.base = f"http://127.0.0.1:{self.srv.server_address[1]}"

    def stop(self):
        self.srv.shutdown()
        self.srv.server_close()

    def request(self, path, method="GET", body=None, cookie=None, headers=None):
        sent = {"Accept": "application/json", **(headers or {})}
        if body is not None:
            sent["Content-Type"] = "application/json"
        if cookie:
            sent["Cookie"] = f"{frontdoor.COOKIE}={cookie}"
        req = urllib.request.Request(self.base + path, method=method, headers=sent,
                                     data=None if body is None else json.dumps(body).encode())
        opener = urllib.request.build_opener(NoRedirect)
        try:
            with opener.open(req, timeout=30) as r:
                return r.status, r.headers, r.read()
        except urllib.error.HTTPError as e:
            return e.code, e.headers, e.read()

    def sign_in(self):
        status, headers, _ = self.request("/_kg/login", "POST", {"token": OWNER})
        assert status == 200
        cookie = next(v for k, v in headers.items()
                      if k.lower() == "set-cookie" and v.startswith(frontdoor.COOKIE + "="))
        return cookie.split(";")[0].split("=", 1)[1], cookie


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


@pytest.fixture
def door(backends):
    d = Door()
    yield d
    d.stop()


@pytest.mark.parametrize("command", [frontdoor.OPEN_COMMAND, "KG_HOME='/srv/my studio' cudaexplorer open --owner"])
def test_the_door_names_the_owner_link_command_of_the_studio_it_fronts(backends, command):
    """A hosted door names `uv run deploy.py open`; a self-hosted one names its installation's command, in the spent
    link's refusal, the owner-proof refusals, the refusal of an owner link a session asks for, and the account
    page."""
    door = Door(open_command=command)
    try:
        status, _, body = door.request("/_kg/login", "POST", {"code": "1.abc.owner.sig"})
        assert status in (401, 403) and f"run {command} where" in json.loads(body)["error"]
        _, _, page = door.request(frontdoor.ACCOUNT, headers={"Accept": "text/html"})
        page = page.decode()
        assert html.escape(command) in page and (command == frontdoor.OPEN_COMMAND or "deploy.py" not in page)
        # an owner sign-in link asked for by a session, not the owner token, is refused with the same command
        value, _ = door.sign_in()
        csrf = door.srv.RequestHandlerClass.tokens.csrf(value)
        status, _, body = door.request("/_kg/api/login-code", "POST", {"owner": True}, cookie=value,
                                       headers={frontdoor.CSRF_HEADER: csrf})
        refusal = json.loads(body)["error"]
        assert status == 403 and f"run {command} on" in refusal
        assert command == frontdoor.OPEN_COMMAND or "deploy.py" not in refusal
    finally:
        door.stop()
    handler = types.SimpleNamespace(open_command=command)
    assert command in frontdoor.Door._owner_proof_refusal(handler, "", 0)[2]


def test_a_request_without_credentials_reaches_no_backend(door):
    status, _, body = door.request("/lineinfo/api/status")
    assert status == 401 and b"headers" not in body
    status, headers, _ = door.request("/lineinfo/", headers={"Accept": "text/html"})
    assert status == 302 and headers["Location"].startswith("/_kg/login")
    assert door.request("/lineinfo/api/status", headers={"Authorization": "Bearer kgs-wrong"})[0] in (401, 403)


def test_the_door_replaces_actor_headers_and_drops_forwarded_ones(door):
    spoofed = {"Authorization": f"Bearer {OWNER}", "X-KScope-Actor": "human:someone-else",
               "X-KScope-Actor-Sig": "0" * 64, "X-KScope-Actor-Ts": "1", "X-Forwarded-For": "203.0.113.9",
               "Cookie": "planted=1"}
    status, _, body = door.request("/lineinfo/api/status", headers=spoofed)
    assert status == 200
    got = {}
    for name, value in json.loads(body)["headers"]:
        got.setdefault(name.lower(), []).append(value)
    assert got["x-kscope-actor"] != ["human:someone-else"] and len(got["x-kscope-actor"]) == 1
    assert got["x-kscope-actor-sig"] != ["0" * 64]
    assert "x-forwarded-for" not in got and "cookie" not in got


def test_an_agent_token_reaches_the_studio_but_not_the_console(door):
    auth = {"Authorization": f"Bearer {AGENT}"}
    assert door.request("/lineinfo/api/status", headers=auth)[0] == 200
    assert door.request("/_kg/api/status", headers=auth)[0] == 401


LIGHT = ["MOV", "LDG|STG", r"^IMAD\.WIDE.*R\d{1,3}, R\d{1,3}$", r"FFMA.{0,40}R1[0-9]{2}", r"(^| )IMAD(\.| |$)", r"\bUR\d+\b",
         r"IMAD R\w+(\.reuse)?, R\w+(\.reuse)?, R\w+(\.reuse)?, RZ", r"(?i)ldg.*\[r[0-9]+\+0x[0-9a-f]+\]", "(?:LD|ST)G?.E",
         r"[^],]+]", "[]a]", "[^a]",r"[\w.]+ c\[0x0\]", "R1 +R2*?", r"\w{20}", ".{60}", "[0-9a-f]{16}", r"\." * 256, "", " "]
HEAVY = ["(?:[^,]{1,40}[^;]{1,40}){1,40}~", "(a{9}){9}", "a{60}{60}", "a{9}?{9}", "a{9}*{9}", "(?x)a{ 9 }", "(?x: a { 99 } )", "a{601}",
         "a{600,}", r"\w{21}", r"\W" * 21, "[^a]{61}", "[ab]{61}", r"[^\w,]{0,21}", "." * 61, r"\pL{9}", r"\p{Greek}", r"\x{61}{9}",
         "[a&&[b]]", "[[:alpha:]]", "(?P<n>a)", "(?<n>a)", "(?s-u).", "a{,9}", "a{0009}", "{9}", "a{", "[a", "a\\", r"\Aa", r"\d{61}",
         "[]", "[^]", r"[][\w]]{200}", r"[^][\w]]{200}", "[\t-~]+", "a\n", "\u017f", "[\u0394\u0416]"]


def test_a_corpus_search_takes_a_light_pattern_from_anyone_and_any_pattern_from_the_owner(door):
    """The viewer's search helper is one per architecture for everyone, so the door takes a pattern from anyone but
    the owner only when its size is bounded (door_preview.isa_light_pattern)."""
    assert [q for q in LIGHT if not door_preview.isa_light_pattern(q)] == []
    assert [q for q in HEAVY if door_preview.isa_light_pattern(q)] == []
    light, heavy = (urllib.parse.quote(patterns[0], safe="") for patterns in (LIGHT[2:], HEAVY))
    agent, owner = ({"Authorization": f"Bearer {token}"} for token in (AGENT, OWNER))
    for path in ("/api/search?q=", "/api/search?q=MOV&q=", "//api/search?q="):     # the viewer folds the slashes
        status, _, body = door.request(f"/isa{path}{heavy}", headers=agent)
        assert status == 403 and json.loads(body)["error"] == door_preview.ISA_LIGHT_REFUSED, path
    for path, who in ((f"/api/search?q={light}", agent), (f"/api/isa_search?q={heavy}", agent),
                      (f"/api/search?q={heavy}", owner)):
        status, _, body = door.request("/isa" + path, headers=who)
        assert status == 200 and json.loads(body)["path"] == path


def test_sign_in_sets_a_strict_cookie_and_refuses_another_site(door):
    _, cookie = door.sign_in()
    attrs = {a.strip().lower() for a in cookie.split(";")[1:]}
    assert {"httponly", "secure", "samesite=strict"} <= attrs
    status, _, _ = door.request("/_kg/login", "POST", {"token": OWNER}, headers={"Origin": "https://evil.example"})
    assert status == 403


def test_a_cookie_cannot_change_settings_without_the_consoles_csrf_token(door):
    value, _ = door.sign_in()
    assert door.request("/_kg/api/status", cookie=value)[0] == 200
    status, _, body = door.request("/_kg/api/settings", "POST", {"warm_minutes": 5}, cookie=value)
    assert status == 403 and b"CSRF" in body
    status, _, _ = door.request("/lineinfo/api/kernel_new", "POST", {}, cookie=value,
                                headers={"Origin": "https://evil.example"})
    assert status == 403


def test_a_signed_out_cookie_stays_refused_after_the_door_restarts(backends, tmp_path):
    first = Door(signed_out_dir=tmp_path)
    try:
        value, _ = first.sign_in()
        assert first.request("/_kg/api/status", cookie=value)[0] == 200
        status, _, body = first.request("/_kg/logout", "POST", {}, cookie=value)
        assert status == 200 and json.loads(body)["cleared"] is True
        assert first.request("/_kg/api/status", cookie=value)[0] == 401
    finally:
        first.stop()
    saved = tmp_path / frontdoor.SIGNED_OUT
    assert saved.stat().st_mode & 0o077 == 0 and value not in saved.read_text()
    second = Door(signed_out_dir=tmp_path)
    try:
        assert second.request("/_kg/api/status", cookie=value)[0] == 401
        fresh, _ = second.sign_in()
        assert second.request("/_kg/api/status", cookie=fresh)[0] == 200
    finally:
        second.stop()


def test_a_passive_door_refuses_a_session_the_active_door_signed_out(backends, tmp_path):
    """Modal runs two web functions, and the passive one's door answers the console too (_app_control)."""
    active = Door(signed_out_dir=tmp_path)
    passive = Door(signed_out_dir=tmp_path, signed_out_read_only=True)     # started before the sign-out
    try:
        value, _ = active.sign_in()
        assert passive.request("/_kg/api/status", cookie=value)[0] == 200
        assert active.request("/_kg/logout", "POST", {}, cookie=value)[0] == 200
        frontdoor.reread_signed_out(passive.srv)
        assert passive.request("/_kg/api/status", cookie=value)[0] == 401
        late = Door(signed_out_dir=tmp_path, signed_out_read_only=True)
        try:
            assert late.request("/_kg/api/status", cookie=value)[0] == 401
        finally:
            late.stop()
        saved = (tmp_path / frontdoor.SIGNED_OUT).read_text()
        own, _ = passive.sign_in()
        assert passive.request("/_kg/logout", "POST", {}, cookie=own)[0] == 200
        assert passive.request("/_kg/api/status", cookie=own)[0] == 401
        assert (tmp_path / frontdoor.SIGNED_OUT).read_text() == saved       # the active door is the one writer
    finally:
        active.stop()
        passive.stop()


def _control(tmp_path, monkeypatch, passive):
    """A studio Deployment's control mixin with Modal and the studio's processes faked away. ``calls`` records the
    Volume reloads and the door rereads in order."""
    import _app_control

    made, calls = {}, []
    vol = types.SimpleNamespace(reload=lambda: calls.append("reload"))
    monkeypatch.setitem(sys.modules, "app", types.SimpleNamespace(VOL=str(tmp_path), PORT=0, data_vol=vol,
                                                                  SETTINGS_COPY="studio/settings.json"))
    monkeypatch.setattr(frontdoor, "make_server", lambda *a, **kw: made.update(kw) or "door")
    monkeypatch.setattr(frontdoor, "serve_in_thread", lambda srv: None)
    monkeypatch.setattr(frontdoor, "reread_signed_out", lambda srv: calls.append(f"reread {srv}"))

    class Control(_app_control._AppControlMixin):
        tokens = None
        np = False
        settings = {"nonpreemptible": True}       # the other web function is the active one
        LOOP_POLL_S = 0.001
        REREAD_SIGN_OUTS_S = 0.01

        def hooks(self):
            return None

        def loop(self):
            pass

        def after_door(self, passive=False):
            pass

        def refresh_settings(self):               # as the console's status call keeps them fresh
            self._settings_at = time.time()

    c = Control()
    c.passive = passive
    c.boot = {"clock": {}, "t0": 0.0}
    c._after_door_done = threading.Event()
    c._settings_at = time.time()
    c.stop = threading.Event()
    c._serve_frontdoor(b"", passive=passive)
    return c, made, calls


def test_the_studio_gives_both_doors_the_sign_out_file_and_only_the_active_one_writes_it(tmp_path, monkeypatch):
    sync_dir = str(tmp_path / "studio")
    _, made, _ = _control(tmp_path, monkeypatch, passive=True)
    assert made["signed_out_dir"] == sync_dir and made["signed_out_read_only"] is True
    assert not (tmp_path / "studio").exists()               # a passive container writes nothing on the Volume
    _, made, _ = _control(tmp_path, monkeypatch, passive=False)
    assert made["signed_out_dir"] == sync_dir and made["signed_out_read_only"] is False
    assert (tmp_path / "studio").is_dir()


def test_a_passive_studio_keeps_rereading_the_sign_outs_after_reloading_the_volume(tmp_path, monkeypatch):
    import _app_control

    c, _, calls = _control(tmp_path, monkeypatch, passive=True)
    threading.Timer(0.3, c.stop.set).start()
    _app_control._AppControlMixin.loop(c)          # the real loop, which Control stubs for _serve_frontdoor
    assert len(calls) >= 4 and calls == ["reload", "reread door"] * (len(calls) // 2)


def test_a_reread_forgets_expired_sign_outs(backends, tmp_path):
    door = Door(signed_out_dir=tmp_path, signed_out_read_only=True)
    try:
        held = door.srv.RequestHandlerClass.signed_out
        held.update({"old": int(time.time()) - 5, "live": int(time.time()) + 3600})
        frontdoor.reread_signed_out(door.srv)
        assert set(held) == {"live"}
    finally:
        door.stop()
