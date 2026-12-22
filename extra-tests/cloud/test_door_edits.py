"""The front door counts each edit once, from before it reaches KernelScope until its answer is out. A save waits for the
count to fall to zero, and so does a stop, after which the door lets no edit through."""
import json
import threading
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import frontdoor
import pytest

OWNER = "kgs-" + "test-owner-token-0123456789abcdefghijklmn"


@pytest.fixture()
def door(monkeypatch):
    """(call, hooks, seen): ``call`` sends one request through a running door, and ``seen`` lists what reached
    KernelScope as (method, edits under way)."""
    seen = []

    class Hooks(frontdoor.Hooks):
        started = done = 0
        closed = None

        def on_mutation_start(self):
            self.started += 1

        def on_mutation_done(self):
            self.done += 1

        def unavailable(self):
            return self.closed

    hooks = Hooks()

    class KernelScope(BaseHTTPRequestHandler):
        def _any(self):
            self.rfile.read(int(self.headers.get("Content-Length") or 0))
            seen.append((self.command, hooks.started - hooks.done))
            self.send_response(200)
            self.send_header("Content-Length", "2")
            self.end_headers()
            self.wfile.write(b"{}")

        do_GET = do_POST = _any

        def log_message(self, *args):
            pass

    backend = ThreadingHTTPServer(("127.0.0.1", 0), KernelScope)
    monkeypatch.setattr(frontdoor, "KSCOPE", backend.server_address)
    tokens = frontdoor.Tokens(json.dumps({"owner": OWNER, "agents": {}}))
    srv = frontdoor.make_server("127.0.0.1", 0, tokens, b"test-actor-key-0123456789abcdef", hooks)
    for server in (backend, srv):
        threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True).start()

    def call(method, path="/lineinfo/api/kernels", body=None):
        request = urllib.request.Request(f"http://127.0.0.1:{srv.server_address[1]}{path}", method=method, data=body,
                                         headers={"Authorization": "Bearer " + OWNER, "Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(request, timeout=30) as reply:
                return reply.status, reply.read()
        except urllib.error.HTTPError as exc:
            return exc.code, exc.read()
    yield call, hooks, seen
    for server in (srv, backend):
        server.shutdown()
        server.server_close()


def test_an_edit_counts_once_and_a_read_not_at_all(door):
    call, hooks, seen = door
    assert call("POST", body=b"{}")[0] == 200 and call("GET")[0] == 200
    assert seen == [("POST", 1), ("GET", 0)]
    assert hooks.started == hooks.done == 1


def test_an_edit_whose_body_arrived_after_the_door_closed_is_refused(door, monkeypatch):
    call, hooks, seen = door
    # the door asks this once it has the whole body
    monkeypatch.setattr(hooks, "backend_ready", lambda *_: setattr(hooks, "closed", "it is stopping") or True)
    status, said = call("POST", body=b"{}")
    assert status == 503 and b"stopped serving (it is stopping)" in said
    assert seen == [] and hooks.started == hooks.done == 1, "the stop would wait for it for ever"
