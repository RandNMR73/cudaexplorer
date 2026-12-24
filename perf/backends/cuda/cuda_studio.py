"""Talks to the person's own studio through this repository's `cx.py ... mcp`, which holds the credentials and the guard on GPU work.

One adapter is kept open for one answer, and its calls can overlap. Nothing here knows what a kernel is.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
ENV = "cudaexplorer"        # what deploy.py calls its installation


class StudioError(RuntimeError):
    """The studio refused or didn't answer; the text is for the person."""


def installation() -> Path | None:
    """The private file that deploy.py leaves. $CUDA_PERF_CONFIG names another one."""
    named = os.environ.get("CUDA_PERF_CONFIG")
    if named:
        return Path(named).expanduser()
    base = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "cudaexplorer"
    found = [p for p in base.glob(f"*/{ENV}/cudaexplorer.json") if p.is_file()]
    return max(found, key=lambda p: p.stat().st_mtime, default=None)


class Studio:
    def __init__(self, gpu, config=None):
        self.gpu, path = gpu, config or installation()
        uv = shutil.which("uv")
        if not uv or not path:
            raise StudioError("The studio isn't installed. " + ("Run: uv run deploy.py" if uv else "Install uv, then run: uv run deploy.py"))
        self.p = subprocess.Popen([uv, "run", "--quiet", "--no-project", "--script", str(ROOT / "cx.py"), "--config", str(path), "--studio",
                                   "--boundary", "modal", "--gpu-type", gpu, "mcp"], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                  stderr=subprocess.DEVNULL, text=True, encoding="utf-8", start_new_session=True)
        self.lock, self.waiting, self.next = threading.Lock(), {}, 0
        self.gone = False
        threading.Thread(target=self._read, daemon=True).start()
        self._ask("initialize", {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "perf", "version": "1"}}, 90)
        self._send({"jsonrpc": "2.0", "method": "notifications/initialized"})

    def __enter__(self):
        return self

    def __exit__(self, *_):
        try:
            self.p.stdin.close()
            self.p.wait(5)
        except (OSError, subprocess.TimeoutExpired):
            self.p.kill()
            self.p.wait()

    def _read(self):
        for line in self.p.stdout:
            try:
                got = json.loads(line)
            except ValueError:
                continue
            slot = self.waiting.pop(got.get("id"), None)
            if slot:
                slot[1] = got
                slot[0].set()
        self.gone = True
        for slot in list(self.waiting.values()):
            slot[0].set()

    def _send(self, message):
        try:
            with self.lock:
                self.p.stdin.write(json.dumps(message) + "\n")
                self.p.stdin.flush()
        except OSError:
            raise StudioError("The connection to the studio ended.") from None

    def _ask(self, method, params, wait_s):
        with self.lock:
            self.next += 1
            key = self.next
            slot = self.waiting[key] = [threading.Event(), None]
        self._send({"jsonrpc": "2.0", "id": key, "method": method, "params": params})
        slot[0].wait(wait_s) if not self.gone else None
        self.waiting.pop(key, None)
        if slot[1] is None:
            raise StudioError("The connection to the studio ended." if self.gone else f"The studio didn't answer in {wait_s:.0f} seconds. A GPU job may still be running: uv run cx.py --studio call run_status")
        if "error" in slot[1]:
            raise StudioError(str(slot[1]["error"].get("message", slot[1]["error"])))
        return slot[1]["result"]

    def call(self, tool, wait_s=420, **data):
        """The tool's reply, following a pending GPU job to its end. A refusal is raised with the studio's own words."""
        end = time.monotonic() + wait_s
        reply = self._once(tool, data, wait_s)
        while reply.get("pending") and reply.get("id") and time.monotonic() < end:
            reply = self._once("run_result", {"id": reply["id"], "wait_s": 30, **({"detail": data["detail"]} if "detail" in data else {})}, 90)
        if reply.get("pending"):
            raise StudioError(f"The GPU job is still running after {wait_s} seconds.")
        if reply.get("ok") is False:
            raise StudioError(". ".join(str(reply[k]).rstrip(".") for k in ("error", "hint") if reply.get(k)) + ".")
        return reply

    def _once(self, tool, data, wait_s):
        got = self._ask("tools/call", {"name": tool, "arguments": data}, wait_s)
        body = got.get("structuredContent")
        if body is None:
            text = "\n".join(c.get("text", "") for c in got.get("content", []))
            try:
                body = json.loads(text)
            except ValueError:
                body = {"ok": not got.get("isError"), "error": text, "text": text}
        if got.get("isError") and body.get("ok") is not False:
            body = {"ok": False, "error": body.get("error") or str(body)[:400]}
        return body
