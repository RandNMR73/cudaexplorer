"""The SASS pane's column answers, sent in the reply of the request that makes the listing: a phased build's phase A
reply, and an inline patch's own reply, which brings the patched rows too.

The page draws a listing once, with its columns (docs/LOADING.md), so after such a reply it used to ask
``sass_pane`` (the bytes column), ``sass_pipe`` (the bank column's head) and ``profile_source`` (the ncu column) for
the new rows and wait for them: one more round trip before the paint, about 200 ms on Modal, and two after a patch,
whose rows the page first asked of ``latency_recompute``. The answers are computed here instead, in the serve process,
where the page's own reads of a posted listing run (serve/op_reads.py), from rows read as the pane reads them
(``listing_src.of_rows``, the twin of the page's hidden tail) and posted as the pane posts them
(``listing_src.pane_body``, ``post_body``). The page keeps each answer under the key of the request it would have sent
itself (``AppLive.seedSassColumns``), so an answer it would not have asked for is never read.

Both asks are ``{function, sass_pane, sass_pipe, profile_source}`` (app_sass.js sassColumnsAsk): the function the pane
draws, whether its bytes column wants ``sass_pane``, the extras of its ``sass_pipe`` request (``head``, ``mem_cycles``,
``bank_stall_hides``) or null, and whether its ncu column wants ``profile_source``. dispatch takes the ask off the body
before the op runs (:func:`take`), so the op never sees it.

- A phased ``recompile`` sends it as ``columns`` (KEY), answered from the rows its phase A reply carries. Its MCP tool
  never takes the key, and the op refuses it anywhere else. ``KSCOPE_REPLY_COLUMNS=0`` turns this off.
- An ``inline_sass`` request sends it as ``_columns`` (PATCH_KEY). The page alone sends it (page_surface.PAGE_KEYS), so
  no schema lists it. An agent's call over MCP passes keys that start with "_" (mcp_binding), so dispatch drops it
  there, and the call gets the plain reply. The rows come from the snapshot that would answer the page's
  ``latency_recompute`` (latency_ops.snapshot_read), and the reply gains them as ``patched_rows``, the
  ``latency_recompute`` reply.

The reply's ``columns`` holds the answers the ops gave with 200, each as the op returned it. Whatever could not be
answered here is left out, and the page asks for it as before. For a patch that includes a pipeline model that would
wait more than PIPE_WAIT_S for another one, because the patch's own verdict waits for this reply. A serve that sheds
load adds nothing (dispatch).
"""
from __future__ import annotations

import hashlib
import json
import os
import time
from typing import Optional, Tuple

from ..occupancy import canon_arch
from . import listing_src
from .validate import Refusal, _OpConfig

KEY = "columns"
PATCH_KEY = "_columns"
ASK_KEYS = frozenset({"function", "sass_pane", "sass_pipe", "profile_source"})
PIPE_KEYS = frozenset({"head", "mem_cycles", "bank_stall_hides"})
#: the most a patch's reply waits for a pipeline model another request runs
PIPE_WAIT_S = 0.25


class PatchAsk(dict):
    """An inline patch's ask (:func:`take`), which :func:`attach` answers with the patched rows."""


def enabled() -> bool:
    return os.environ.get("KSCOPE_REPLY_COLUMNS", "1") != "0"


def ask_error(ask, key: str = KEY) -> Optional[str]:
    """Why a request's ask (its ``key``) is malformed, or None."""
    if ask is None:
        return None
    if not isinstance(ask, dict):
        return f"'{key}' must be an object: {{function, sass_pane, sass_pipe, profile_source}}"
    extra = sorted(set(ask) - ASK_KEYS)
    if extra:
        return f"'{key}' takes {sorted(ASK_KEYS)}, not {extra}"
    if not isinstance(ask.get("function"), str) or not ask["function"]:
        return f"'{key}.function' must be the function the pane draws"
    pipe = ask.get("sass_pipe")
    if pipe is not None and (not isinstance(pipe, dict) or set(pipe) - PIPE_KEYS):
        return f"'{key}.sass_pipe' must be null or an object of {sorted(PIPE_KEYS)}"
    return None


def take(op_name: str, body, via_mcp: bool) -> Tuple[object, Optional[dict], Optional[str]]:
    """``(body without the ask, the ask, why it is malformed)`` of a request. An agent's call keeps no ask: a build's
    ``columns`` stays in its body, where the op refuses it, and a patch's ``_columns`` is dropped."""
    if not isinstance(body, dict):
        return body, None, None
    if op_name == "recompile" and KEY in body and body.get("phased") is True and not via_mcp:
        body = dict(body)
        ask = body.pop(KEY)
        why = ask_error(ask)
        return body, (None if why else ask), why
    if op_name != "inline_sass" or PATCH_KEY not in body:
        return body, None, None
    body = dict(body)
    ask = body.pop(PATCH_KEY)
    if ask is None or via_mcp:
        return body, None, None
    why = ask_error(ask, PATCH_KEY)
    return body, (None if why else PatchAsk(ask)), why


def attach(cfg: _OpConfig, ask: Optional[dict], reply) -> None:
    """Add the answers ``ask`` wants (:func:`take`) to the reply of the request that sent it: ``columns`` to a phase A
    reply, and ``patched_rows`` and ``columns`` to an inline patch's reply; never raises."""
    if not ask or not isinstance(reply, dict) or reply.get("ok") is not True:
        return
    if isinstance(ask, PatchAsk):
        _attach_patch(cfg, ask, reply)
    elif enabled():
        _attach_phase_a(cfg, ask, reply)


# ---- a phased build's phase A reply ----

def _view_function(reply: dict, function: str):
    """``(arch, rows, flow)`` of ``function`` in the view the phase A reply carries, or None."""
    for key in ("fast_slice", "fast_view"):
        view = reply.get(key)
        fns = view.get("functions") if isinstance(view, dict) else None
        F = fns.get(function) if isinstance(fns, dict) else None
        if isinstance(F, dict):
            return view.get("arch") or reply.get("arch"), F.get("split_insns"), F.get("flow")
    return None


def _attach_phase_a(cfg: _OpConfig, ask: dict, reply: dict) -> None:
    t0 = time.monotonic()
    try:
        _phase_a_columns(cfg, ask, reply)
    except Exception:       # noqa: BLE001 — an accelerator: the page asks for whatever is missing
        reply.pop(KEY, None)
    stages = reply.get("phase_a_stages")
    if isinstance(stages, dict):
        # what the answers added to the reply's wait, beside op_total_ms (the worker's own)
        stages["columns_ms"] = round(1000 * (time.monotonic() - t0), 1)


def _phase_a_columns(cfg: _OpConfig, ask: dict, reply: dict) -> None:
    function = ask["function"]
    got = _view_function(reply, function)
    if got is None:
        return
    arch, rows, flow = got
    canon = canon_arch(arch) if isinstance(arch, str) else None
    if canon is None or not isinstance(rows, list) or not isinstance(flow, dict) \
            or not isinstance(flow.get("rw"), list):
        return
    L = listing_src.of_rows(reply.get("name") or "", function, canon, 0, "phase_a", rows, flow)
    out = {"function": function}
    from .validate import advanced_arch_refusal
    if advanced_arch_refusal("sass_pane", canon):
        # a CUDA-only arch has no SASS analyses here (validate.advanced_target_refusal), nor in the page's own asks
        ask = dict(ask, sass_pane=False, sass_pipe=None)
    if ask.get("sass_pane"):
        from .sass_pane_ops import op_sass_pane
        out["sass_pane"] = _answer(op_sass_pane, cfg, listing_src.pane_body(L))
    pipe = ask.get("sass_pipe")
    if isinstance(pipe, dict) and flow.get("blocks"):
        from .pipe_ops import op_sass_pipe
        q = dict(listing_src.post_body(L), format="json")
        q.update({k: pipe[k] for k in PIPE_KEYS if pipe.get(k) is not None and pipe.get(k) is not False})
        if isinstance(q.get("head"), int) and len(flow["rw"]) <= q["head"]:
            del q["head"]        # the head would cover the listing whole: the pane asks the whole answer then
        out["sass_pipe"] = _answer(op_sass_pipe, cfg, q)
    if ask.get("profile_source") and reply.get("name"):
        sha = _identity_sha(rows)
        if sha:
            from .profile_read_ops import _op_profile_source
            ans = _answer(_op_profile_source, cfg, {"name": reply["name"], "function": function,
                                                    "sass_sha256": sha})
            out["profile_source"] = dict(ans, sass_sha256=sha) if ans is not None else None
    reply[KEY] = {k: v for k, v in out.items() if v is not None}


# ---- an inline patch's reply ----

def _attach_patch(cfg: _OpConfig, ask: dict, reply: dict) -> None:
    """Add the patched rows and their column answers to a patch's reply."""
    if not reply.get("patch_id"):
        return
    t0 = time.monotonic()
    try:
        rows = _patched_rows(cfg, ask["function"], reply, t0)
        if rows is None:
            return
        reply["patched_rows"] = rows
        reply["columns"] = _patch_columns(cfg, ask, rows)
        # what the page's own read of these rows starts: the model of the whole listing, which it asks for next
        from .pipe_ops import prime_rows
        prime_rows(cfg, rows)
    except Exception:       # noqa: BLE001 — an accelerator: the page asks for whatever is missing
        return
    # what the answers added to the reply's wait, beside the op's own timings
    timings = reply.get("timings_ms")
    if isinstance(timings, dict):
        timings["reply_columns"] = round(1000 * (time.monotonic() - t0), 1)


def _patched_rows(cfg: _OpConfig, function: str, reply: dict, t0: float) -> Optional[dict]:
    """The ``latency_recompute`` reply for the patch this reply made, or None when its snapshot cannot answer it."""
    from . import latency_ops
    name = reply.get("name")
    read = latency_ops.snapshot_read(cfg, {"name": name, "function": function})
    # a patch or an undo since: those rows are another state's, and the page reads what is active then
    if read is None or read["target"].get("patch_id") != reply["patch_id"]:
        return None
    return latency_ops._snapshot_payload(name, function, read["arch"], read["sha"], read["target"], read["snap"],
                                         None, t0)


def _patch_columns(cfg: _OpConfig, ask: dict, rows: dict) -> dict:
    """The answers ``ask`` wants for the listing in ``rows``, each as the page's own request would get it."""
    function = ask["function"]
    entry = rows["functions"].get(function) or {}
    insns, flow, arch = entry.get("insns"), entry.get("flow"), canon_arch(rows.get("arch"))
    if arch is None or not isinstance(insns, list) or not isinstance(flow, dict) \
            or not isinstance(flow.get("rw"), list) or not flow.get("blocks"):
        return {}
    listing = listing_src.of_rows(rows["name"], function, arch, rows["target"]["patch_id"], "latency_recompute",
                                  insns, flow)
    out = {}
    if ask.get("sass_pane"):
        from .sass_pane_ops import op_sass_pane
        out["sass_pane"] = _answer(op_sass_pane, cfg, listing_src.pane_body(listing))
    if ask.get("sass_pipe") is not None:
        from .op_reads import within
        from .pipe_ops import op_sass_pipe
        body = dict(listing_src.post_body(listing), **ask["sass_pipe"])
        if isinstance(body.get("head"), int) and len(flow["rw"]) <= body["head"]:
            del body["head"]        # the head would cover the listing whole: the pane asks the whole answer then
        out["sass_pipe"] = _answer(op_sass_pipe, cfg, within(PIPE_WAIT_S, body))
    sha = _identity_sha(insns) if ask.get("profile_source") else None
    if sha:
        from .profile_read_ops import _op_profile_source
        page = _answer(_op_profile_source, cfg, {"name": rows["name"], "function": function, "sass_sha256": sha})
        out["profile_source"] = page and dict(page, sass_sha256=sha)
    return {k: v for k, v in out.items() if v is not None}


# ---- both ----

def _answer(fn, cfg: _OpConfig, body: dict) -> Optional[dict]:
    """The op's 200 reply, a refusal in words included (profile_source's no_matching_profile), or None."""
    try:
        code, out = fn(cfg, body)
    except Refusal:
        return None
    return out if code == 200 and isinstance(out, dict) else None


def _identity_sha(rows: list) -> Optional[str]:
    """The sha256 the ncu column sends as ``sass_sha256``: of the function's split rows' [[addr, encoding], ...]
    JSON, its hidden tail included, as ncusource.js identityOf writes it (the encoding without 0x, lower case,
    32 digits)."""
    pairs = []
    for r in rows:
        if r.get("label") is not None:
            continue
        if r.get("ic") is None or r.get("addr") is None:
            return None
        pairs.append([int(r["addr"]), str(r["ic"]).lower().removeprefix("0x").zfill(32)])
    if not pairs:
        return None
    return hashlib.sha256(json.dumps(pairs, separators=(",", ":")).encode()).hexdigest()
