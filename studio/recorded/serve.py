#!/usr/bin/env python3
"""The whole IDE from this checkout, driven by recorded replies: no CUDA, no Modal, no network.

    python3 studio/recorded/serve.py                 replay (the default)
    python3 studio/recorded/serve.py --record        re-record from the public site (maintainers)

Replay serves studio/kernelscope/webui and sass-isa/viewer from disk, so an interface change shows on reload, and
answers every API call from replies.json.gz. A call that was not recorded gets a 503 that says so: nothing is made
up. Compiling and running need a real studio (docs/local.md).
"""
import argparse
import gzip
import hashlib
import http.client
import http.server
import json
import mimetypes
import re
import sys
import urllib.parse
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
WEBUI = ROOT / "studio/kernelscope/webui"
VIEWER = ROOT / "sass-isa/viewer"
STORE = Path(__file__).with_name("replies.json.gz")
UPSTREAM = "www.cudaexplorer.com"
# What the door adds to the page for a visitor (docs/VISITOR_PREVIEW.md), and data-recorded for the banner.
MARKS = (b'<html data-recorded="1" data-kg-preview="1" data-kg-preview-gpu="NVIDIA GeForce RTX 5070" '
         b'data-kg-preview-arch="sm_120a" data-kg-preview-isa="1" data-kg-workspace="shared:m"')
SAID = "This is the recorded example, so nothing compiles or runs here. Start a real studio with uv run local.py."
# The example's comments were written for the public site: accounts, free runs, a Build that builds. Here each promise that isn't true gives way
# to one that is, of the same length, so that every position in the recording still points at the same character.
TRUE_HERE = [(a, b.ljust(len(a))) for a, b in (
    ("This is an example kernel you can modify and compile for yourself.", "This is a recorded example. It can't be changed or built here."),
    ("Registered users can also run their kernels on the server's GPU for free", "Build says how to build a kernel of your own, and what that costs."),
    ("and use advanced profiling tools!", "Looking around costs nothing."),
    ("Edit the code and press Build to see how its SASS changes.", "The SASS shown is the one that ran in this recording."),
    ("then press Build.", "in a real studio."))]
mimetypes.add_type("text/javascript", ".js")
mimetypes.add_type("text/javascript", ".mjs")
mimetypes.add_type("font/ttf", ".ttf")


def key(method, path, body):
    """One call's name in the store: its method, its path and a digest of its body."""
    return f"{method} {path} {hashlib.sha256(body).hexdigest()[:16] if body else '-'}"


def true_here(text):
    for a, b in TRUE_HERE:
        text = text.replace(a, b)
    return text


def load():
    return json.loads(gzip.decompress(STORE.read_bytes())) if STORE.is_file() else {}


def find(store, method, path, body):
    """The recorded reply for a call: the exact one, else the one recorded for the same path."""
    exact = store.get(key(method, path, body))
    if exact:
        return exact
    bare = path.split("?")[0]
    same = [v for k, v in store.items() if k.startswith(f"{method} {bare}") and k.split(" ")[1].split("?")[0] == bare]
    return same[0] if len(same) == 1 else None


class Handler(http.server.BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    store, record, more = {}, False, b""

    def reply(self, code, data, kind="application/json"):
        self.send_response(code)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(data)

    def static(self, path):
        for prefix, base in (("/ide/", WEBUI), ("/isa/", VIEWER)):
            if path.startswith(prefix):
                rel = urllib.parse.unquote(path[len(prefix):]) or "index.html"
                file = base / rel                       # some files are links into other parts of the checkout
                if ".." not in Path(rel).parts and file.resolve().is_relative_to(ROOT) and file.is_file():
                    return file
        return None

    def fetch(self, method, path, body):
        conn = http.client.HTTPSConnection(UPSTREAM, timeout=30)
        headers = {"Content-Type": self.headers.get("Content-Type", "application/json"),
                   "Accept-Encoding": "identity", "Origin": f"https://{UPSTREAM}"}
        conn.request(method, path, body or None, headers)
        got = conn.getresponse()
        return got.status, got.getheader("Content-Type") or "application/json", got.read()

    def answer(self):
        host = (self.headers.get("Host") or "").rsplit(":", 1)[0]
        if host not in ("127.0.0.1", "localhost"):
            return self.reply(403, b'{"error":"local only"}')
        body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
        bare = self.path.split("?")[0]
        if bare == "/":
            self.send_response(302)
            self.send_header("Location", "/ide/#p=scratch&t=guest_kernel")
            self.send_header("Content-Length", "0")
            self.end_headers()
            return None
        if self.command in ("GET", "HEAD"):
            file = self.static(bare)
            if file:
                kind = mimetypes.guess_type(file.name)[0] or "application/octet-stream"
                data = file.read_bytes()
                if file == WEBUI / "index.html":
                    data = data.replace(b"<html ", MARKS + self.more + b" ", 1)
                return self.reply(200, data, kind)
        hit = find(self.store, self.command, self.path, body)
        if hit is None and self.record:
            code, kind, data = self.fetch(self.command, self.path, body)
            print(f"recorded {code} {self.command} {self.path[:90]} {len(data)}", file=sys.stderr)
            if code == 200 and re.match(r"application/json|text/", kind):
                hit = {"kind": kind, "body": data.decode()}
                self.store[key(self.command, self.path, body)] = hit
                STORE.write_bytes(gzip.compress(json.dumps(self.store, sort_keys=True).encode(), 9, mtime=0))
            else:
                return self.reply(code, data, kind)
        if hit is None:
            return self.reply(503, json.dumps({"error": SAID, "recorded": True}).encode())
        return self.reply(200, (hit["body"] if self.record else true_here(hit["body"])).encode(), hit["kind"])

    do_GET = do_POST = do_HEAD = answer

    def log_message(self, *_):
        pass


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--port", type=int, default=8764)
    parser.add_argument("--record", action="store_true", help="fetch missing replies from the public site")
    args = parser.parse_args()
    Handler.store, Handler.record = load(), args.record
    server = http.server.ThreadingHTTPServer(("127.0.0.1", args.port), Handler)
    print(f"CUDA Explorer, recorded example: http://127.0.0.1:{args.port}/", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
